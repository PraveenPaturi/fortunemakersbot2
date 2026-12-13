import os
import re
from dataclasses import dataclass, field

from playwright.async_api import Page


class SiteError(Exception):
    pass


async def launch_browser(p, headless: bool):
    """Chromium launcher. Some sites (Milkyway) return a server error to the old headless mode,
    so headless runs use Chromium's new headless mode, which looks like a normal browser."""
    if headless:
        return await p.chromium.launch(headless=False, args=["--headless=new"])
    return await p.chromium.launch(headless=False)


@dataclass
class Selectors:
    username: str = "input[placeholder*='account' i]"
    password: str = "input[placeholder*='password' i]"
    captcha_input: str = "input[placeholder*='verification' i]"
    captcha_area: str = "input[placeholder*='verification' i] >> xpath=ancestor::div[contains(@class,'el-form-item')][1]"
    login_button: str = "button:has-text('Sign in')"
    menu_parent: str = ".el-submenu__title:has-text('Game User')"  # collapsible parent of user_menu
    user_menu: str = "li.el-menu-item:text-is('User Management')"
    search_input: str = "input[placeholder='Please enter your search content']"
    search_button: str = "button:has-text('search')"
    rows: str = "table tbody tr"
    editor_button: str = "text=editor"
    load_option: str = ".el-dropdown-menu__item:text-is('Recharge')"
    redeem_option: str = ".el-dropdown-menu__item:text-is('Redeem')"
    amount_input: str = ".el-dialog:visible input[type=number]"
    confirm_button: str = ".el-dialog:visible button:has-text('Confirm')"


@dataclass
class Site:
    """Config-driven site. Override methods in a subclass for odd sites."""

    key: str  # name typed in Telegram, e.g. "juwa"
    selectors: Selectors = field(default_factory=Selectors)
    home_path: str = "/HomeDetail"  # page shown after login; redirects to /login when logged out
    supports_reports: bool = True
    logged_in_marker: str | None = None  # URL fragment that proves login worked (default: URL no longer has "login")
    record_paths: dict | None = None  # {"Recharge Record": "/path", "Redeem Record": "/path"}; None = use the menu

    # URL / credentials come from env: <KEY>_URL, <KEY>_USER, <KEY>_PASS
    @property
    def url(self) -> str:
        return self._env("URL")

    def _env(self, suffix: str) -> str:
        name = f"{self.key.upper()}_{suffix}"
        value = os.getenv(name)
        if not value:
            raise SiteError(f"Missing {name} in .env")
        return value

    @property
    def state_file(self) -> str:
        return f"state/{self.key}.json"

    @property
    def home_url(self) -> str:
        # <KEY>_URL is the login page; the logged-in home page is its sibling.
        return self.url.rstrip("/").rsplit("/", 1)[0] + self.home_path

    @property
    def _session_file(self) -> str:
        return f"state/{self.key}.session.json"

    async def new_context(self, browser):
        """Browser context with the saved cookies, localStorage and sessionStorage."""
        context = await browser.new_context(storage_state=self.state_file)
        if os.path.exists(self._session_file):
            with open(self._session_file, encoding="utf-8") as f:
                data = f.read()
            await context.add_init_script(
                f"try{{const d={data};for(const k in d)sessionStorage.setItem(k,d[k]);}}catch(e){{}}"
            )
        return context

    async def save_session(self, context, page: Page) -> None:
        await context.storage_state(path=self.state_file)
        data = await page.evaluate("JSON.stringify(Object.fromEntries(Object.entries(sessionStorage)))")
        with open(self._session_file, "w", encoding="utf-8") as f:
            f.write(data)

    async def check_session(self, page: Page) -> None:
        await page.goto(self.home_url, wait_until="commit", timeout=60000)
        try:
            await page.wait_for_selector(".el-menu-item, .el-submenu, .el-menu, input[type=password]", timeout=40000)
        except Exception:
            pass
        # An expired login does not always redirect: the page loads, then a "Login timeout" box appears.
        await page.wait_for_timeout(2500)
        expired_box = page.get_by_text(re.compile(r"login (message )?timed out|log in again", re.I))
        if "login" in page.url.lower() or await expired_box.count():
            raise SiteError(f"Session expired. Send /{self.key} status")

    async def find_account(self, page: Page, name: str) -> None:
        s = self.selectors
        user_menu = page.locator(s.user_menu).first
        try:
            await user_menu.wait_for(state="visible", timeout=3000)
        except Exception:
            # Submenu collapsed: open it (force, since the menu animation keeps it "unstable")
            await page.locator(s.menu_parent).first.click(force=True)
            await user_menu.wait_for(state="visible", timeout=10000)
        await page.wait_for_timeout(500)
        await user_menu.click(force=True)
        await page.wait_for_timeout(1500)
        await page.locator(s.search_input).first.fill(name)
        await page.locator(s.search_button).first.click()
        await page.wait_for_timeout(1500)
        rows = page.locator(s.rows).filter(has_text=name)
        try:
            await rows.first.wait_for(timeout=8000)
        except Exception:
            pass
        count = await rows.count()
        if count == 0:
            raise SiteError(f"No account matching '{name}'")
        if count > 1:
            raise SiteError(f"{count} accounts match '{name}'; use the exact name")
        await rows.first.locator(s.editor_button).first.click()

    async def _submit(self, page: Page, option: str, amount: str) -> None:
        s = self.selectors
        await page.locator(option).first.click()
        await page.locator(s.amount_input).last.fill(amount)
        await page.locator(s.confirm_button).last.click()
        toast = page.locator(".el-message").last
        try:
            await toast.wait_for(state="visible", timeout=15000)
        except Exception:
            raise SiteError("No confirmation from site; check manually")
        text = (await toast.inner_text()).strip()
        if "el-message--success" not in (await toast.get_attribute("class") or ""):
            raise SiteError(text)

    async def run(self, page: Page, action: str, amount: str, name: str) -> None:
        await self.check_session(page)
        await self.find_account(page, name)
        option = self.selectors.load_option if action == "load" else self.selectors.redeem_option
        await self._submit(page, option, amount)
