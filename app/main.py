"""Revive: NDR rescue agent for Dellivery. FastAPI entrypoint."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api import auth, chat, eval_hooks, ops, webhooks
from app.config import get_settings
from app.db import init_db, utcnow
from app.security import install_log_filter
from app.services import runtime, workers

STATIC = Path(__file__).parent / "static"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
log = logging.getLogger("revive")


@asynccontextmanager
async def lifespan(app: FastAPI):
    install_log_filter()
    init_db()
    runtime.state["started_at"] = utcnow().isoformat()
    s = get_settings()
    tasks: list[asyncio.Task] = []
    try:
        await workers.ensure_pilot_tenant()
        await workers.register_webhook()
    except Exception as exc:  # never block startup on the flaky sandbox
        log.warning("pilot setup incomplete: %s", type(exc).__name__)
    if s.workers_enabled:
        tasks = workers.start_all()
    log.info("revive started (workers=%s, eval_hooks=%s, llm=%s)", s.workers_enabled, s.eval_hooks_enabled,
             s.llm_enabled and bool(s.openai_api_key))
    yield
    for t in tasks:
        t.cancel()
    await runtime.factory().aclose()


app = FastAPI(title="Revive – Dellivery NDR rescue", version="1.0", lifespan=lifespan,
              docs_url="/api/docs", redoc_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    if not request.url.path.startswith("/api/docs"):
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; frame-ancestors 'none'",
        )
    return resp


@app.exception_handler(KeyError)
async def key_error(_: Request, exc: KeyError):
    return JSONResponse({"detail": "not found"}, status_code=404)


app.include_router(auth.router)
app.include_router(eval_hooks.router)
app.include_router(chat.router)
app.include_router(ops.router)
app.include_router(webhooks.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def root():
    return RedirectResponse("/ops")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/ops")
def ops_page():
    return FileResponse(STATIC / "ops.html")


@app.get("/login")
def login_page():
    return FileResponse(STATIC / "login.html")


@app.get("/c/{token}")
def chat_page(token: str):
    return FileResponse(STATIC / "chat.html")
