"""
Kayak 探针。Kayak URL 模板:
  https://www.kayak.com/flights/PVG-CTS/2027-02-04/2027-02-14
  https://www.kayak.com/flights/SYX-CTS/2027-02-08    (oneway)
"""
import asyncio
import json
import sys
from pathlib import Path

from playwright.async_api import async_playwright
from playwright_stealth import Stealth


def build_kayak_url(origin: str, dest: str, out: str, back: str | None = None) -> str:
    if back:
        return f"https://www.kayak.com/flights/{origin}-{dest}/{out}/{back}"
    else:
        return f"https://www.kayak.com/flights/{origin}-{dest}/{out}"


async def main(rid: str = "PVG-CTS-RT", headed: bool = False):
    sys.path.insert(0, str(Path(__file__).parent))
    from routes import ROUTES
    route = next(r for r in ROUTES if r["id"] == rid)
    url = build_kayak_url(route["origin"], route["dest"], route["out"], route.get("back"))
    print(f"Route: {route['label']}")
    print(f"URL: {url}\n")

    user_data_dir = Path.home() / ".cache" / "flight_monitor_chrome"
    user_data_dir.mkdir(parents=True, exist_ok=True)

    async with Stealth().use_async(async_playwright()) as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=not headed,
            channel="chrome",
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
            locale="en-US",
            timezone_id="America/Los_Angeles",
            viewport={"width": 1440, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            print(f"navigate error: {e}")

        print(f"Title: {await page.title()!r}")
        # 等价格出现 (Kayak 用 USD 货币,价格形如 $123)
        for i in range(12):
            await page.wait_for_timeout(2500)
            body = (await page.text_content("body") or "")[:3000]
            if "$" in body and "Flight" in body:
                print(f"  prices appeared after ~{(i+1)*2.5:.0f}s")
                break
        await page.wait_for_timeout(2000)

        out_dir = Path(__file__).parent / "data"
        await page.screenshot(path=str(out_dir / f"kayak_{rid}.png"), full_page=False)

        info = await page.evaluate(
            """() => {
                const text = document.body.innerText || '';
                const hasUSD = /\\$\\d/.test(text);
                const isBlocked = /captcha|verify|challenge|blocked|access denied/i.test(text);
                // 找出疑似价格元素 - 数字范围 100-9999
                const priceEls = Array.from(document.querySelectorAll('div, span'))
                    .filter(el => {
                        const t = (el.innerText || '').trim();
                        return /^\\$\\d{3,4}$/.test(t);
                    })
                    .slice(0, 10)
                    .map(el => ({text: el.innerText.trim(), cls: el.className.slice(0, 60)}));
                return {
                    title: document.title,
                    hasUSD, isBlocked,
                    body_sample: text.slice(0, 600),
                    price_els: priceEls,
                };
            }"""
        )
        print(json.dumps(info, indent=2, ensure_ascii=False))

        if headed:
            await page.wait_for_timeout(20000)
        await ctx.close()


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "PVG-CTS-RT"
    headed = "--headed" in sys.argv
    asyncio.run(main(rid, headed=headed))
