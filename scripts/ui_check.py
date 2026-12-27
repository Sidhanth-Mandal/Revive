"""Headless UI check (Edge via Playwright): log in, open a conversation, open the customer chat.
Saves screenshots to data/ui_*.png and prints any browser console errors."""
import asyncio
import os
import sys

from playwright.async_api import async_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
PW = os.environ.get("OPS_PASSWORD", "revive-demo")


async def main():
    sys.stdout.reconfigure(encoding="utf-8")
    errors = []
    async with async_playwright() as p:
        b = await p.chromium.launch(channel="msedge", headless=True)
        ctx = await b.new_context(viewport={"width": 1500, "height": 900})
        page = await ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        await page.goto(BASE + "/login")
        await page.fill("#name", "Fatima")
        await page.fill("#pw", PW)
        await page.click("button[type=submit]")
        await page.wait_for_url("**/ops")
        await page.select_option("#source", "all")
        await page.wait_for_timeout(2500)
        await page.screenshot(path="data/ui_ops.png")
        items = await page.query_selector_all(".item")
        print("list items:", len(items))
        if items:
            await items[0].click()
            await page.wait_for_timeout(1500)
            await page.screenshot(path="data/ui_detail.png")
            for tab in ("TMS writes", "LLM view"):
                btn = page.locator(".subtabs button", has_text=tab)
                if await btn.count():
                    await btn.first.click()
                    await page.wait_for_timeout(400)
            await page.screenshot(path="data/ui_detail_llm.png")
            href = await page.get_attribute("a[href^='/c/']", "href")
            chat = await ctx.new_page()
            chat.on("pageerror", lambda e: errors.append(f"chat pageerror: {e}"))
            await chat.goto(BASE + href)
            await chat.wait_for_timeout(1500)
            await chat.screenshot(path="data/ui_chat.png")
        for tab in ("metrics", "sim", "brands", "evals", "system"):
            await page.click(f"#tabs button[data-tab={tab}]")
            await page.wait_for_timeout(900)
            await page.screenshot(path=f"data/ui_tab_{tab}.png")
        await b.close()
    print("errors:", errors or "none")


asyncio.run(main())
