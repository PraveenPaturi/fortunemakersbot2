"""Telegram-driven login: bot fills user/password, sends the CAPTCHA image, a person types the code."""
import os

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from sites import SITES, SiteError, launch_browser

class Pending:
    def __init__(self, pw: Playwright, browser: Browser, context: BrowserContext, page: Page):
        self.pw, self.browser, self.context, self.page = pw, browser, context, page

    async def close(self) -> None:
        await self.browser.close()
        await self.pw.stop()


_pending: dict[str, Pending] = {}


def is_pending(key: str) -> bool:
    return key in _pending


async def session_active(key: str, headless: bool) -> bool:
    site = SITES[key]
    if not os.path.exists(site.state_file):
        return False
    async with async_playwright() as p:
        browser = await launch_browser(p, headless)
        try:
            context = await site.new_context(browser)
            page = await context.new_page()
            await site.check_session(page)
            return True
        except SiteError:
            return False
        finally:
            await browser.close()


async def _captcha_png(page: Page, site) -> bytes:
    # Let the CAPTCHA image finish loading; an early screenshot shows it blank.
    try:
        await page.wait_for_function(
            "() => { const i=[...document.images].filter(x=>x.offsetWidth>20 && x.offsetHeight>10);"
            " return i.length>0 && i.every(x=>x.complete && x.naturalWidth>0); }",
            timeout=10000,
        )
    except Exception:
        pass
    await page.wait_for_timeout(1000)
    box = page.locator(site.selectors.captcha_area).first
    if await box.count():
        # Clip screenshot: element.screenshot() waits for the element to stop moving, which never happens here.
        rect = await box.bounding_box()
        if rect:
            return await page.screenshot(clip=rect)
    return await page.screenshot()


async def start_login(key: str, headless: bool) -> bytes:
    """Fill credentials and return the CAPTCHA screenshot."""
    await cancel(key)
    site = SITES[key]
    pw = await async_playwright().start()
    browser = await launch_browser(pw, headless)
    context = await browser.new_context(device_scale_factor=3)  # sharper, easier-to-read CAPTCHA photo
    page = await context.new_page()
    _pending[key] = Pending(pw, browser, context, page)
    try:
        await page.goto(site.url, wait_until="domcontentloaded")
        await page.wait_for_selector(site.selectors.username, timeout=15000)
        await page.locator(site.selectors.username).first.fill(site._env("USER"))
        await page.locator(site.selectors.password).first.fill(site._env("PASS"))
        return await _captcha_png(page, site)
    except Exception:
        await cancel(key)
        raise


async def submit_code(key: str, code: str) -> tuple[bool, bytes | None]:
    """Returns (logged_in, new_captcha_png_if_failed)."""
    pend = _pending[key]
    page = pend.page
    site = SITES[key]
    s = site.selectors
    # A failed attempt reloads the login form and clears every field, so fill them all again.
    await page.locator(s.username).first.fill(site._env("USER"))
    await page.locator(s.password).first.fill(site._env("PASS"))
    await page.locator(s.captcha_input).first.fill(code)
    await page.locator(s.login_button).first.click(force=True)
    marker = (site.logged_in_marker or "").lower()
    try:
        await page.wait_for_url(
            lambda u: marker in u.lower() if marker else "login" not in u.lower(), timeout=8000
        )
    except Exception:
        # Wrong code: close the site's error box (if any) so the new CAPTCHA is visible and photographed alone.
        try:
            await page.locator("text=OK").first.click(timeout=2000)
        except Exception:
            pass
        await page.wait_for_timeout(500)
        return False, await _captcha_png(page, SITES[key])
    await SITES[key].save_session(pend.context, page)
    await cancel(key)
    return True, None


async def cancel(key: str) -> None:
    pend = _pending.pop(key, None)
    if pend:
        await pend.close()
