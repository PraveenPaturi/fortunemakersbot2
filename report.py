import os
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from playwright.async_api import async_playwright, Page

from sites import SITES, SiteError, launch_browser

IST = ZoneInfo("Asia/Kolkata")


async def _read_table(page: Page) -> list[dict]:
    """Read all pages of the record table currently shown. Columns are matched by header text."""
    tables = page.locator("table")
    # Find the record table by its header row: it has an "Account" column and many others
    # (pages can contain other small tables, e.g. a player-info panel).
    hdr_idx, headers = -1, []
    for i in range(await tables.count()):
        texts = [(await h.inner_text()).strip() for h in await tables.nth(i).locator("th").all()]
        if "Account" in texts and len(texts) >= 6:
            hdr_idx, headers = i, texts
            break
    if hdr_idx < 0:
        raise SiteError("record table not found on the page")
    rows: list[dict] = []
    while True:
        for tr in await tables.nth(hdr_idx + 1).locator("tbody tr").all():
            cells = [(await c.inner_text()).strip() for c in await tr.locator("td").all()]
            if len(cells) == len(headers):
                rows.append(dict(zip(headers, cells)))
        nxt = page.locator(".el-pagination .btn-next, button:visible:text-is('next')")
        if await nxt.count() == 0 or await nxt.first.is_disabled():
            return rows
        await nxt.first.click(force=True)
        await page.wait_for_timeout(1500)


def _num(text: str) -> float:
    try:
        return abs(float(text.replace(",", "")))
    except ValueError:
        return 0.0


def _amount(row: dict, header: str) -> float:
    if header in row:
        return _num(row[header])
    # fall back to a column whose name starts like the wanted one (not the Cashier columns)
    for key, value in row.items():
        if key.lower().startswith(header.lower()[:6]) and "cashier" not in key.lower():
            return _num(value)
    return 0.0


async def fetch_totals(page: Page, site, menu: str, amount_header: str) -> dict[str, float]:
    if site.record_paths:
        base = site.url.rstrip("/").rsplit("/", 1)[0]
        for attempt in range(3):  # the site is slow and sometimes stays blank; reload and wait again
            await page.goto(base + site.record_paths[menu], wait_until="commit", timeout=60000)
            try:
                await page.wait_for_selector("button:has-text('search')", timeout=45000)
                break
            except Exception:
                if attempt == 2:
                    raise SiteError("page did not load (blank page); try again")
        if hasattr(site, "_dismiss_popups"):
            await site._dismiss_popups(page, wait_first=True)
    else:
        await page.locator(f"li.el-menu-item:text-is('{menu}')").first.click()
        await page.wait_for_timeout(1500)
    await page.locator("button:has-text('search')").first.click(force=True)  # date range defaults to today
    try:  # the list loads slowly; wait for the first data row (a day with no activity just waits this out)
        await page.wait_for_selector("table tbody tr td", timeout=15000)
    except Exception:
        pass
    await page.wait_for_timeout(1500)
    totals: dict[str, float] = defaultdict(float)
    for row in await _read_table(page):
        name = row.get("Account", "").lower()
        if name:
            totals[name] += _amount(row, amount_header)
    return totals


async def build_report(site_key: str, headless: bool = True) -> str:
    site = SITES[site_key]
    if not site.supports_reports:
        raise SiteError("reports are not set up for this site yet")
    if not os.path.exists(site.state_file):
        raise SiteError(f"No session. Send /{site_key} status")
    async with async_playwright() as p:
        browser = await launch_browser(p, headless)
        try:
            context = await site.new_context(browser)
            page = await context.new_page()
            await site.check_session(page)
            if not site.record_paths:
                await page.locator("text=Game User").first.click()
            loads = await fetch_totals(page, site, "Recharge Record", "Recharged")
            redeems = await fetch_totals(page, site, "Redeem Record", "Redeemed")
        finally:
            await browser.close()

    names = sorted(set(loads) | set(redeems))
    fmt = lambda v: f"{v:g}"
    lines = [f"{site_key} report {datetime.now(IST):%Y-%m-%d}"]
    for n in names:
        lines.append(f"{n}: load {fmt(loads.get(n, 0))}, redeem {fmt(redeems.get(n, 0))}")
    if not names:
        lines.append("No activity today.")
    else:
        lines.append(f"TOTAL: load {fmt(sum(loads.values()))}, redeem {fmt(sum(redeems.values()))}")
    return "\n".join(lines)
