from .base import Selectors, Site, SiteError, launch_browser
from .gamevault import GameVault
from .milkyway import Milkyway

# Key = site name typed in Telegram: "load 5 Bob juwa".
# Add up to six; override only selectors that differ from the defaults.
SITES: dict[str, Site] = {
    "juwa": Site("juwa"),
    "juwa2": Site("juwa2"),
    # Different layout: own login selectors, user list at /userManagement, panel buttons for Recharge/Redeem.
    "gamevault": GameVault(
        "gamevault",
        Selectors(
            username="input[placeholder='Username']",
            password="input[placeholder='Password']",
            captcha_input="input:not([placeholder]):not([type=checkbox])",
            captcha_area="img",
            login_button="button:has-text('Login')",
            search_input="input[placeholder='Please enter your search content']",
            search_button="button:visible:has-text('search')",
            rows="table tbody tr:has(button:has-text('editor'))",
            editor_button="button:has-text('editor')",
            load_option="button:visible:has-text('Recharge')",
            redeem_option="button:visible:has-text('Redeem')",
            amount_input="[role=dialog]:visible input[type=number]",
            confirm_button="[role=dialog]:visible button:has-text('Confirm')",
        ),
        home_path="/HomeDetail",
        supports_reports=True,
        record_paths={"Recharge Record": "/rechargeRecord", "Redeem Record": "/redeemRecord"},
    ),
    # Milkyway: ASP.NET with iframes, load/redeem only (no reports).
    "milkyway": Milkyway(
        "milkyway",
        Selectors(
            username="input[placeholder='Enter your username']",
            password="input[placeholder='Enter your password']",
            captcha_input="input[placeholder='Code']",
            captcha_area="#ImageCheck",
            login_button="text=Login in",
        ),
        supports_reports=False,
        logged_in_marker="Store.aspx",
    ),
    # "site2": Site("site2", Selectors(user_menu="text=Players", load_option="text=Deposit")),
    # "site3": Site("site3"),
    # "site4": Site("site4"),
    # "site5": Site("site5"),
    # "site6": Site("site6"),
}

__all__ = ["SITES", "Site", "SiteError", "Selectors", "launch_browser"]
