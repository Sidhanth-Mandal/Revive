import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="revive-test-")
os.environ.update({
    "DATABASE_URL": f"sqlite:///{Path(_tmp, 'test.db').as_posix()}",
    "LLM_ENABLED": "false",
    "WORKERS_ENABLED": "false",
    "EVAL_HOOKS_ENABLED": "true",
    "TMS_API_KEY": "tms_test_pilot_key",
    "OPS_PASSWORD": "test-pw",
    "APP_SECRET": "test-secret",
    "PUBLIC_BASE_URL": "",
})

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app import db  # noqa: E402
from app.agent import dates  # noqa: E402

db.init_db(os.environ["DATABASE_URL"])

MONDAY_7AM = datetime(2026, 12, 28, 7, 0, tzinfo=dates.IST)


@pytest.fixture(autouse=True)
def frozen_clock():
    dates.freeze(MONDAY_7AM)
    yield
    dates.freeze(None)


@pytest.fixture
def fake_tms():
    from app.services import runtime
    from app.tms.client import ClientFactory
    from evals.fake_tms import FakeTms

    fake = FakeTms(seed=3)
    factory = ClientFactory("https://fake-tms", rate_per_min=10000, reserve=0, timeout_s=5,
                            http=httpx.AsyncClient(transport=fake.transport()))
    runtime.set_factory(factory)
    import uuid

    fake.key = f"tms_fake_{uuid.uuid4().hex}"
    fake.tenant = runtime.ensure_tenant(fake.key, "eval", "test")
    yield fake
