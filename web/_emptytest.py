"""BUILD-3 empty-state check: serve a data dir with NO files, expect no crashes."""
import asyncio, os, re, tempfile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from playwright.async_api import async_playwright

SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
os.makedirs(SHOTS, exist_ok=True)

async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        ctx = await browser.new_context(viewport={"width": 390, "height": 844})
        page = await ctx.new_page()
        errs = []
        page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(str(e)))
        for pg in ["flame", "positions", "watchlist", "log"]:
            await page.goto(f"http://127.0.0.1:8090/web/?data=./_emptytest_/#" + pg, wait_until="networkidle")
            await page.wait_for_timeout(700)
            body = await page.evaluate("document.querySelector('.page.active').innerText.slice(0,80)")
            print(f"[{pg}] {body!r}")
        await page.goto("http://127.0.0.1:8090/web/?data=./_emptytest_/#flame", wait_until="networkidle")
        await page.wait_for_timeout(700)
        await page.screenshot(path=os.path.join(SHOTS, "empty_state_phone.png"), full_page=True)
        print("shot: empty_state_phone.png")
        # hard errors only (404s logged as console errors are expected)
        hard = [e for e in errs if "404" not in e and "Failed to load resource" not in e and "log.jsonl" not in e]
        print(f"console errors: {len(errs)} total, {len(hard)} non-404")
        for e in hard[:10]:
            print("  -", e[:160])
        await ctx.close(); await browser.close()

asyncio.run(main())