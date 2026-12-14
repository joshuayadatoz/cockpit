"""SCALP-2 verification: screenshot scalp.html (desktop+phone), index scalp-tab
toggle both ways, and the 4 ladder pages; collect console errors."""
import asyncio, os
from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:8090/web/"
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
os.makedirs(SHOTS, exist_ok=True)

async def shot(page, name, full=True):
    path = os.path.join(SHOTS, name)
    await page.screenshot(path=path, full_page=full)
    print("shot:", path)

async def main():
    errors_all = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        # ---- desktop 1280x900 ----
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await ctx.new_page()
        page.on("console", lambda m: errors_all.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors_all.append(str(e)))

        # scalp.html with real data_scalp data
        await page.goto(BASE + "scalp.html", wait_until="networkidle")
        await page.wait_for_timeout(3000)  # let DS poll land + render
        await shot(page, "scalp_desktop.png")

        # toggle: scalp.html -> index.html (scalp dir, SCALP tab present)
        await page.goto(BASE + "scalp.html?data=../data_scalp/", wait_until="networkidle")
        await page.wait_for_timeout(1500)
        await page.click("#tab-ladder")
        await page.wait_for_timeout(3500)
        n_tabs = await page.evaluate("document.querySelectorAll('.tab').length")
        has_scalp_page = await page.evaluate("!!document.getElementById('page-scalp')")
        print(f"index-after-toggle: tabs={n_tabs} scalp_section={has_scalp_page} url={page.url}")
        await shot(page, "scalp_toggle_index_flame.png")
        await page.evaluate("showPage('scalp')")
        await page.wait_for_timeout(400)
        await shot(page, "scalp_toggle_index_scalp.png")

        # ladder pages unbroken (default data dir)
        for pg in ["flame", "positions", "watchlist", "log"]:
            await page.goto(BASE + "index.html#" + pg, wait_until="networkidle")
            await page.wait_for_timeout(2500)
            await shot(page, f"ladder_{pg}.png")

        # back-link check: index.html?data=scalp -> scalp.html via topbar toggle
        await page.goto(BASE + "index.html?data=../data_scalp/#scalp", wait_until="networkidle")
        await page.wait_for_timeout(2500)
        await shot(page, "scalp_toggle_index_scalp2.png")
        await ctx.close()

        # ---- phone 390x844 ----
        ctx = await browser.new_context(viewport={"width": 390, "height": 844},
                                        device_scale_factor=2, is_mobile=True)
        page = await ctx.new_page()
        page.on("pageerror", lambda e: errors_all.append("[phone] " + str(e)))
        await page.goto(BASE + "scalp.html", wait_until="networkidle")
        await page.wait_for_timeout(3000)
        await shot(page, "scalp_phone.png")
        await ctx.close()
        await browser.close()

    print("\nCONSOLE ERRORS:", len(errors_all))
    for e in errors_all:
        print("  -", e[:250])

asyncio.run(main())