"""Check the OIDC account menu with intercepted API responses, no real IdP."""

import argparse
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--web", required=True)
parser.add_argument("--api", required=True)
parser.add_argument("--output", required=True, type=Path)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
state = {"role": "anonymous", "logout_status": 503}
logout_calls = []
errors = []


def api(route):
    path = urlsplit(route.request.url).path
    headers = {
        "Access-Control-Allow-Origin": args.web,
        "Access-Control-Allow-Credentials": "true",
    }
    if path == "/auth/logout":
        assert route.request.method == "POST" and route.request.post_data is None
        logout_calls.append(path)
        if state["logout_status"] == 204:
            state["role"] = "anonymous"
        route.fulfill(status=state["logout_status"], headers=headers)
    elif path == "/v1/admin/access" and state["role"] != "anonymous":
        route.fulfill(
            json={
                "scope": "current_workspace",
                "identity_mode": "oidc",
                "allowed": state["role"] == "admin",
            },
            headers=headers,
        )
    else:
        route.fulfill(status=401, json={}, headers=headers)


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge", headless=True)
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route(args.api + "/**", api)
        page.goto(args.web, wait_until="networkidle")
        login = page.get_by_role("link", name="登录", exact=True)
        expect(login).to_have_attribute("href", args.api + "/auth/login")
        assert not logout_calls

        for role, width in (("member", 1440), ("admin", 390)):
            state["role"] = role
            page.set_viewport_size({"width": width, "height": 900})
            page.reload(wait_until="networkidle")
            page.get_by_label("账户菜单").click()
            expect(page.get_by_role("link", name="个人设置")).to_be_visible()
            expect(page.get_by_role("link", name="管理员控制台")).to_have_count(
                1 if role == "admin" else 0
            )
            expect(page.get_by_role("button", name="退出登录")).to_be_enabled()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(args.output / f"account-{role}-{width}.png"))

        page.get_by_role("button", name="退出登录").click()
        expect(page.get_by_role("alert").filter(has_text="暂时无法确认已退出")).to_be_visible()
        expect(login).to_have_count(0)
        assert logout_calls == ["/auth/logout"]
        state["logout_status"] = 204
        page.get_by_role("button", name="退出登录").click()
        expect(login).to_be_visible()
        assert logout_calls == ["/auth/logout", "/auth/logout"] and not errors, errors
        page.goto(args.web + "/settings/account")
        main = page.locator("main")
        expect(main.get_by_role("heading", name="账户与安全", exact=True)).to_be_visible()
        expect(main.get_by_role("link", name="登录", exact=True)).to_have_attribute(
            "href", args.api + "/auth/login"
        )
        state["role"] = "member"
        state["logout_status"] = 503
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 900})
            page.reload(wait_until="networkidle")
            expect(main.get_by_text("组织账号登录", exact=True)).to_be_visible()
            expect(main.get_by_role("link", name="账户与安全", exact=True)).to_have_attribute(
                "aria-current", "page"
            )
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(args.output / f"account-settings-{width}.png"))
        logout = main.get_by_role("button", name="退出登录", exact=True)
        logout.click()
        expect(main.get_by_role("alert").filter(has_text="暂时无法确认已退出")).to_be_visible()
        state["logout_status"] = 204
        logout.click()
        expect(page).to_have_url(args.web + "/")
        expect(page.get_by_role("link", name="登录", exact=True)).to_be_visible()
        assert len(logout_calls) == 4 and not errors, errors
        print("PASS: OIDC account menu and desktop/mobile account settings with logout retry")
    finally:
        browser.close()
