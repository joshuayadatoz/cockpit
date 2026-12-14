"""BUILD-3 verification: screenshot 4 pages x phone+desktop, collect console errors."""
import asyncio, os, sys
from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:8090/web/"
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
PAGES = ["flame", "positions", "watchlist", "log"]
VIEWPORTS = {"phone": (390, 844), "desktop": (1280, 900)}
os.makedirs(SHOTS, exist_ok=True)

async def main():
    errors_all = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        for vp_name, (w, h) in VIEWPORTS.items():
            ctx = await browser.new_context(viewport={"width": w, "height": h},
                                            device_scale_factor=2 if vp_name == "phone" else 1,
                                            is_mobile=(vp_name == "phone"))
            page = await ctx.new_page()
            errs = []
            page.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errs.append(str(e)))
            for pg in PAGES:
                await page.goto(BASE + "#" + pg, wait_until="networkidle")
                await page.wait_for_timeout(2500)  # let DS poll land + render
                # ensure page section visible
                await page.evaluate(f"showPage('{pg}')")
                await page.wait_for_timeout(300)
                path = os.path.join(SHOTS, f"{pg}_{vp_name}.png")
                await page.screenshot(path=path, full_page=True)
                print("shot:", path)
            errors_all[vp_name] = errs
            await ctx.close()
        await browser.close()
    print("\nCONSOLE ERRORS:")
    for vp, errs in errors_all.items():
        print(f"  [{vp}] {len(errs)} errors")
        for e in errs:
            print("    -", e[:200])

asyncio.run(main())