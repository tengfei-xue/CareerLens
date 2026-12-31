"""Actual GitHub search and bookmark HTTP, with explicitly injected failure UI."""

import json
import sys
from pathlib import Path

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
errors, forbidden, checks = [], [], []
with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route(
            "http://127.0.0.1:8000/**",
            lambda route: (forbidden.append(route.request.url), route.abort()),
        )
        # Context loads after roles and hydration; automatic status loads independently.
        with (
            page.expect_response(
                config["api_origin"] + "/v1/learning-resources/automatic",
                timeout=30000,
            ) as automatic,
            page.expect_response(
                lambda response: response.url.startswith(
                    config["api_origin"] + "/v1/learning-resources/context/"
                ),
                timeout=30000,
            ) as context,
            page.expect_response(
                config["api_origin"] + "/v1/learning-resources/discover", timeout=30000
            ) as response,
        ):
            page.goto(config["web_origin"] + "/sources", wait_until="networkidle")
        assert automatic.value.status == 200, automatic.value.text()
        automatic_data = automatic.value.json()
        assert automatic_data["status"] in {"disabled", "waiting", "ready", "unavailable"}
        assert 0 <= automatic_data["new_count"] <= 8
        assert automatic_data["result"] is not None or automatic_data["status"] != "ready"
        assert context.value.status == 200, context.value.text()
        expect(page.get_by_role("combobox", name="准备方向", exact=True)).to_have_value("FastAPI")
        page.screenshot(path=str(output / "S13-ready-1440.png"), full_page=True)
        assert response.value.status == 200, response.value.text()
        data = response.value.json()
        assert data["items"] and data["topic"] == "FastAPI"
        (output / "public-results.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
        learning = page.get_by_role("region", name="为目标岗位查找资料")
        resource_list = learning.locator("ul > li")
        expect(resource_list).to_have_count(len(data["items"]))
        checks.append("page opens with live GitHub results from the role/profile context")
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S13-results-{width}.png"), full_page=True)
        checks.append("three widths without document overflow")
        resource_list.first.get_by_role("button", name="收藏", exact=True).click()
        expect(
            resource_list.first.get_by_role("button", name="已收藏", exact=True)
        ).to_be_disabled()
        page.screenshot(path=str(output / "S13-saved-390.png"), full_page=True)
        page.get_by_role("combobox", name="准备方向", exact=True).select_option("Redis")
        expect(resource_list).to_have_count(0)
        checks.append("topic switch clears old results")
        page.route(
            config["api_origin"] + "/v1/learning-resources/discover",
            lambda route: route.fulfill(status=503, json={"error": {"code": "UNAVAILABLE"}}),
        )
        page.get_by_role("button", name="查找资料", exact=True).click()
        expect(
            page.get_by_role("region", name="为目标岗位查找资料").get_by_role("alert")
        ).to_contain_text("暂时无法查找公开资料")
        page.screenshot(path=str(output / "S13-failure-390.png"), full_page=True)
        checks.append("explicitly injected unavailable state has safe feedback")
        page.goto(config["web_origin"] + "/sources/saved", wait_until="networkidle")
        expect(
            page.get_by_role("button", name=data["items"][0]["title"][:160], exact=True)
        ).to_be_visible()
        page.screenshot(path=str(output / "S13-persisted-390.png"), full_page=True)
        checks.append("real bookmark write persisted and visible in saved library")
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.goto(config["web_origin"] + "/admin/operations/connections", wait_until="networkidle")
        learning_connection = page.get_by_role("row").filter(has_text="资料检索连接")
        expect(learning_connection).to_contain_text("GitHub 公开仓库")
        expect(learning_connection).not_to_contain_text("正常")
        learning_connection.get_by_role("button", name="查看资料检索连接接入说明").click()
        expect(page.get_by_role("dialog")).to_contain_text("尚未执行来源连通性检查")
        page.screenshot(path=str(output / "S17-learning-capability-1440.png"), full_page=True)
        page.keyboard.press("Escape")
        page.goto(config["web_origin"] + "/settings", wait_until="networkidle")
        automatic_updates = page.get_by_role("checkbox", name="自动检查资料", exact=True)
        new_resource_reminders = page.get_by_role(
            "checkbox", name="发现新资料时在首页提醒", exact=True
        )
        expect(automatic_updates).not_to_be_checked()
        expect(new_resource_reminders).not_to_be_checked()
        expect(new_resource_reminders).to_be_disabled()
        automatic_updates.check()
        new_resource_reminders.check()
        expect(page.get_by_role("button", name="保存修改", exact=True)).to_be_enabled()
        with (
            page.expect_request(
                lambda request: (
                    request.url == config["api_origin"] + "/v1/preferences"
                    and request.method == "PUT"
                ),
                timeout=30000,
            ) as saved_preferences,
            page.expect_response(
                lambda response: (
                    response.url == config["api_origin"] + "/v1/preferences"
                    and response.request.method == "PUT"
                ),
                timeout=30000,
            ) as preference_response,
        ):
            page.get_by_role("button", name="保存修改", exact=True).click()
        payload = saved_preferences.value.post_data_json
        assert payload["learning_updates"] == {"enabled": True, "notify_new": True}
        assert preference_response.value.status == 200, preference_response.value.text()
        expect(page.locator("#defaults-heading")).to_contain_text("使用偏好已保存")
        expect(page.get_by_role("button", name="保存修改", exact=True)).to_have_count(0)
        page.screenshot(path=str(output / "S16-learning-settings-1440.png"), full_page=True)
        checks.append(
            "admin capability and explicit learning-update preference save remain distinct from health"
        )
        assert not errors and not forbidden
    finally:
        close_browser(browser)
        (output / "result.json").write_text(
            json.dumps(
                {"checks": checks, "errors": errors, "forbidden_production_requests": forbidden},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
