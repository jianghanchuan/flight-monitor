"""
单航线调试脚本 — 把 Google Flights 结果页的 DOM 文本和前 N 个结果的
aria-label / innerText 都 dump 到本地,方便我们对照真实页面调整 parser。

用法: .venv/bin/python debug_dump.py [PVG-CTS-RT|SYX-CTS-OW|...]
默认 PVG-CTS-RT。
"""
import asyncio
import json
import sys
from pathlib import Path

from playwright.async_api import async_playwright

from routes import ROUTES
from scraper import build_url


async def dump(route_id: str = "PVG-CTS-RT", headed: bool = False):
    route = next(r for r in ROUTES if r["id"] == route_id)
    url = build_url(route["origin"], route["dest"], route["out"], route.get("back"))
    print(f"Route: {route['label']}")
    print(f"URL: {url}\n")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=not headed, args=[
            "--disable-blink-features=AutomationControlled",
        ])
        ctx = await browser.new_context(
            locale="en-US",
            timezone_id="Asia/Shanghai",
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1440, "height": 900},
        )
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)

        # 重试: 检测 "Oops, something went wrong" 错误页,点 Reload
        for attempt in range(3):
            await page.wait_for_timeout(4000)
            body = (await page.text_content("body") or "")
            if "Oops" in body or "went wrong" in body:
                print(f"  [attempt {attempt+1}] Oops detected, clicking Reload...")
                try:
                    await page.click("text=Reload", timeout=3000)
                    await page.wait_for_timeout(5000)
                except Exception:
                    await page.reload()
                    await page.wait_for_timeout(5000)
            else:
                break

        # 实际的 flight 结果在 [role="tabpanel"] 里,每条是 <li> 含价格
        try:
            await page.wait_for_function(
                "() => document.body.innerText.includes('¥') || document.body.innerText.includes('CN¥') || document.body.innerText.includes('元')",
                timeout=20000,
            )
        except Exception as e:
            print(f"!!! no price text appeared: {e}")

        # 截图
        out_dir = Path(__file__).parent / "data"
        out_dir.mkdir(exist_ok=True)
        await page.screenshot(path=str(out_dir / f"debug_{route_id}.png"), full_page=True)

        # 提取前 12 条:Google Flights 的航班结果是页面里 innerText 含 "¥" 的 <li>
        items = await page.evaluate(
            """() => {
                const allLi = document.querySelectorAll('li');
                const out = [];
                for (const el of allLi) {
                    const t = el.innerText || '';
                    if (!/[¥￥]/.test(t)) continue;
                    if (t.length < 20 || t.length > 1500) continue;
                    out.push({
                        idx: out.length,
                        aria: el.getAttribute('aria-label') || '',
                        text: t.slice(0, 800),
                        cls: el.className.slice(0, 60),
                    });
                    if (out.length >= 15) break;
                }
                return out;
            }"""
        )

        title = await page.title()
        print(f"Page title: {title}")
        print(f"Items found: {len(items)}")

        (out_dir / f"debug_{route_id}.json").write_text(
            json.dumps(items, ensure_ascii=False, indent=2)
        )
        print(f"\nDumped → data/debug_{route_id}.json")
        print(f"Screenshot → data/debug_{route_id}.png\n")

        # 打印前 3 条供肉眼检查
        for it in items[:3]:
            print(f"--- #{it['idx']} ---")
            print(f"ARIA: {it['aria'][:300]}")
            print(f"TEXT: {it['text'][:200]}\n")

        await browser.close()


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "PVG-CTS-RT"
    headed = "--headed" in sys.argv
    asyncio.run(dump(rid, headed=headed))
