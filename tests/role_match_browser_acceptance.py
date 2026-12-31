"""Fixture-only S04 original-line drawer and self-report acceptance against a running Web server.

python tests/role_match_browser_acceptance.py --base-url http://127.0.0.1:3017
No live API, database, or shared runtime is used: all API responses are synthetic.
"""

import argparse
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--base-url", default="http://127.0.0.1:3017")
parser.add_argument("--output", type=Path, default=Path(".local/role-match-browser-qa"))
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)

ROLE = "00000000-0000-4000-8000-000000000071"
OTHER_ROLE = "00000000-0000-4000-8000-000000000072"
HASH = "a" * 64
STAMP = "2026-11-25T08:00:00Z"
DECISIONS = {}
SAVE_ATTEMPTS = []
SOURCE = "https://www.nowcoder.com/jobs/detail/123"
DESCRIPTION = (
    "公司介绍\r为开发者提供基础软件服务\r任职要求\r  - 必须熟悉 Python\r- 熟悉 FastAPI 优先\r"
)
ROLE_RECORD = {
    "id": ROLE,
    "revision": 2,
    "title": "平台工程师",
    "company": "示例科技",
    "location": "上海",
    "source_kind": "platform",
    "source_url": SOURCE,
    "discovery_provider": "nowcoder",
    "provider_job_id": "123",
    "published_at": None,
    "fetched_at": STAMP,
    "availability": "listed_at_fetch",
    "description": DESCRIPTION,
    "content_sha256": HASH,
    "created_at": STAMP,
    "archived": False,
}
OTHER_RECORD = {
    **ROLE_RECORD,
    "id": OTHER_ROLE,
    "title": "数据库工程师",
    "description": "任职要求\n必须熟悉 PostgreSQL",
    "content_sha256": "b" * 64,
}


def context(role):
    requirements = (
        [
            {
                "line": 1,
                "text": "必须熟悉 Python",
                "status": "related_background",
                "source_line": 4,
                "source_text": "  - 必须熟悉 Python",
                "priority": "required",
                "profile_entries": [
                    {
                        "id": "work-1",
                        "title": "后端工程师",
                        "excerpt": "使用 Python 开发平台服务。",
                    }
                ],
            },
            {
                "line": 2,
                "text": "熟悉 FastAPI 优先",
                "status": "not_mentioned",
                "source_line": 5,
                "source_text": "- 熟悉 FastAPI 优先",
                "priority": "preferred",
                "profile_entries": [],
            },
        ]
        if role["id"] == ROLE
        else [
            {
                "line": 1,
                "text": "必须熟悉 PostgreSQL",
                "status": "not_mentioned",
                "source_line": 2,
                "source_text": "必须熟悉 PostgreSQL",
                "priority": "required",
                "profile_entries": [],
            }
        ]
    )
    return {
        "schema_version": "role-preparation-context-v1",
        "role": role,
        "decisions_sha256": "e" * 64,
        "decisions": [
            {
                "requirement_line": item["line"],
                "requirement_sha256": "f" * 64,
                "revision": 0,
                "is_current": False,
                "status": None,
                "detail": None,
                "origin": None,
                **DECISIONS.get((role["id"], item["line"]), {}),
            }
            for item in requirements
        ],
        "profile": {"revision": 3, "content_sha256": HASH},
        "comparison": {
            "schema_version": "role-profile-comparison-v1",
            "role_id": role["id"],
            "role_revision": role["revision"],
            "role_sha256": role["content_sha256"],
            "profile_revision": 3,
            "profile_sha256": HASH,
            "requirements": requirements,
            "summary": {
                "requirement_count": len(requirements),
                "related_background_count": sum(
                    item["status"] == "related_background" for item in requirements
                ),
                "not_mentioned_count": sum(
                    item["status"] == "not_mentioned" for item in requirements
                ),
            },
            "comparison_sha256": "c" * 64,
            "interpretation": "not_mentioned_means_unknown",
        },
    }


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, channel="msedge")
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def api(route):
            path = urlsplit(route.request.url).path
            if path == "/v1/roles":
                route.fulfill(json=[ROLE_RECORD, OTHER_RECORD])
                return
            if path == f"/v1/roles/{ROLE}/requirements/1/decision":
                assert route.request.method == "PUT"
                payload = route.request.post_data_json
                SAVE_ATTEMPTS.append(payload)
                if len(SAVE_ATTEMPTS) == 1:
                    route.fulfill(status=503, json={})
                    return
                assert SAVE_ATTEMPTS[0] == payload, "retry must keep the original request ID"
                DECISIONS[ROLE, 1] = {
                    "status": payload["status"],
                    "detail": payload["detail"],
                    "revision": 1,
                    "is_current": True,
                    "origin": "user_self_report",
                }
                route.fulfill(
                    json={
                        "role_id": ROLE,
                        "requirement_line": 1,
                        "created_at": STAMP,
                        **DECISIONS[ROLE, 1],
                        **{
                            key: payload[key]
                            for key in (
                                "role_revision",
                                "role_sha256",
                                "profile_revision",
                                "profile_sha256",
                                "requirement_sha256",
                            )
                        },
                    }
                )
                return
            if path == f"/v1/roles/{ROLE}/preparation-context":
                route.fulfill(json=context(ROLE_RECORD))
                return
            if path == f"/v1/roles/{OTHER_ROLE}/preparation-context":
                route.fulfill(json=context(OTHER_RECORD))
                return
            if path in (
                f"/v1/roles/{ROLE}/profile-comparison",
                f"/v1/roles/{OTHER_ROLE}/profile-comparison",
            ):
                record = ROLE_RECORD if path.startswith(f"/v1/roles/{ROLE}/") else OTHER_RECORD
                route.fulfill(json=context(record)["comparison"])
                return
            route.fulfill(status=503, json={})

        page.route("http://127.0.0.1:8000/**", api)
        page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
        base_url = args.base_url.rstrip("/")
        page.goto(base_url + "/roles/" + OTHER_ROLE)
        expect(page.get_by_role("heading", name="数据库工程师 · 示例科技")).to_be_visible()
        page.locator(".role-match-index-item").filter(has_text="平台工程师").click()
        expect(page).to_have_url(base_url + "/roles/" + ROLE)

        expect(page.get_by_role("heading", name="平台工程师 · 示例科技")).to_be_visible()
        expect(page.get_by_text("第 2 版", exact=False)).to_be_visible()
        excerpt = page.get_by_text("使用 Python 开发平台服务。", exact=True)
        expect(excerpt).to_be_hidden()
        page.get_by_text("查看相关内容", exact=True).click()
        expect(excerpt).to_be_visible()
        header = page.locator(".role-match-index").bounding_box()
        content = page.locator(".role-match-detail").bounding_box()
        assert header and content and content["y"] >= header["y"] + header["height"]
        assert abs(header["width"] - content["width"]) <= 1
        expect(page.get_by_role("link", name="后端工程师", exact=True)).to_have_attribute(
            "href", "/profile?comparisonRole=" + ROLE
        )

        row = page.locator(".role-requirement-row").first
        row.get_by_text("补充我的情况", exact=True).click()
        row.get_by_role("radio", name="有相关经历").check()
        save = row.get_by_role("button", name="保存我的情况")
        expect(save).to_be_disabled()
        row.get_by_role("textbox", name="简单描述你做过的事").fill("维护过任务队列")
        row.scroll_into_view_if_needed()
        page.screenshot(path=str(args.output / "S04-desktop-self-report.png"))
        save.click()
        expect(row.get_by_role("alert")).to_have_text("暂时无法确认保存结果，请重试。")
        expect(row.get_by_role("textbox")).to_have_value("维护过任务队列")
        save.click()
        expect(row.get_by_role("status")).to_have_text("已保存")
        expect(row.locator(".role-decision-summary p")).to_have_text("维护过任务队列")
        page.reload()
        expect(row.locator(".role-decision-summary p")).to_have_text("维护过任务队列")

        page.get_by_role("button", name="查看岗位原文").click()
        drawer = page.get_by_role("dialog", name="岗位原文")
        expect(drawer).to_be_visible()
        expect(drawer.get_by_text("平台工程师 · 示例科技", exact=True)).to_be_visible()
        expect(drawer.get_by_text("第 2 版", exact=True)).to_be_visible()
        expect(drawer.get_by_text("牛客", exact=True)).to_be_visible()
        expect(drawer.locator("time")).to_have_attribute("datetime", STAMP)
        expect(drawer.get_by_text("发布时间", exact=True)).to_have_count(0)
        expect(drawer.get_by_role("link", name="查看招聘原页 ↗")).to_have_attribute("href", SOURCE)
        expect(drawer.locator(".role-source-selected")).to_have_count(0)
        first_source_line = drawer.locator(".role-source-line").first
        expect(first_source_line).to_contain_text("第 1 行")
        expect(first_source_line.locator("pre")).to_have_text("公司介绍")
        page.locator(".layer-backdrop").click(position={"x": 20, "y": 20})
        expect(page.get_by_role("dialog", name="岗位原文")).to_have_count(0)

        requirement = page.locator(".role-requirement-row").first
        requirement.get_by_role("button", name="查看岗位要求 1，原文第 4 行").click()
        drawer = page.get_by_role("dialog", name="岗位原文")
        selected_source = drawer.locator(".role-source-selected")
        expect(selected_source.get_by_text("原文第 4 行", exact=True)).to_be_visible()
        expect(selected_source.locator("pre")).to_have_text("  - 必须熟悉 Python")
        expect(selected_source.get_by_text("- 熟悉 FastAPI 优先", exact=True)).to_have_count(0)

        page.go_back()
        expect(page).to_have_url(base_url + "/roles/" + OTHER_ROLE)
        expect(page.get_by_role("heading", name="数据库工程师 · 示例科技")).to_be_visible()
        expect(page.get_by_role("dialog", name="岗位原文")).to_have_count(0)
        expect(page.get_by_text("  - 必须熟悉 Python", exact=True)).to_have_count(0)
        expect(page.get_by_text("必须熟悉 PostgreSQL", exact=True)).to_be_visible()
        page.goto(base_url + "/")
        page.get_by_role("navigation", name="面试准备流程").get_by_role(
            "link", name="岗位匹配", exact=True
        ).click()
        expect(page).to_have_url(base_url + "/roles?view=saved")
        expect(page.get_by_role("button", name="我的岗位")).to_have_attribute(
            "aria-pressed", "true"
        )
        saved_role = page.locator(".saved-role-row").filter(has_text="平台工程师")
        expect(saved_role.get_by_role("link", name="设置面试准备", exact=True)).to_have_attribute(
            "href", "/research/new?roleId=" + ROLE
        )
        page.goto(base_url + "/roles/compare")
        expect(page).to_have_url(base_url + "/roles/compare")
        expect(page.get_by_role("heading", name="岗位对比", level=1)).to_be_visible()
        expect(page.get_by_text("还没有选择岗位，至少选 2 个。")).to_be_visible()
        expect(page.locator(".compare-overview")).to_have_count(0)
        page.get_by_role("button", name="对比最近添加的 2 个岗位").click()
        overview = page.locator(".compare-overview")
        expect(overview).to_be_visible()
        expect(overview.locator("tbody tr")).to_have_count(2)
        first_row = overview.locator("tbody tr").filter(has_text="平台工程师")
        second_row = overview.locator("tbody tr").filter(has_text="数据库工程师")
        expect(first_row.get_by_role("link", name="开始准备")).to_have_attribute(
            "href", "/research/new?roleId=" + ROLE
        )
        expect(second_row.get_by_role("link", name="开始准备")).to_have_attribute(
            "href", "/research/new?roleId=" + OTHER_ROLE
        )
        first_column = page.locator(".compare-role-column").filter(has_text="平台工程师")
        second_column = page.locator(".compare-role-column").filter(has_text="数据库工程师")
        expect(first_column.get_by_text("必须熟悉 Python", exact=True)).to_be_visible()
        expect(first_column.get_by_text("背景里对应：后端工程师", exact=True)).to_be_visible()
        expect(second_column.get_by_text("必须熟悉 PostgreSQL", exact=True)).to_be_visible()
        expect(second_column.get_by_text("背景暂未提及", exact=True)).to_be_visible()
        expect(second_column.get_by_role("link", name="补充背景")).to_have_attribute(
            "href", "/profile?comparisonRole=" + OTHER_ROLE
        )
        first_box = first_column.bounding_box()
        second_box = second_column.bounding_box()
        assert first_box and second_box and second_box["x"] > first_box["x"]
        page.get_by_role("button", name="只看背景暂未提及").click()
        expect(first_column.get_by_text("熟悉 FastAPI 优先", exact=True)).to_be_visible()
        expect(first_column.get_by_text("必须熟悉 Python", exact=True)).to_have_count(0)
        expect(
            second_column.get_by_text("这个岗位没有背景暂未提及的要求。", exact=True)
        ).to_have_count(0)
        page.get_by_role("button", name="全部", exact=True).click()
        expect(first_column.get_by_text("必须熟悉 Python", exact=True)).to_be_visible()
        page.get_by_role("checkbox", name="数据库工程师 · 示例科技").click()
        expect(overview.locator("tbody tr")).to_have_count(1)
        expect(second_column).to_have_count(0)
        expect(page.get_by_text("再选 1 个岗位即可开始并排对比。")).to_be_visible()
        page.get_by_role("checkbox", name="数据库工程师 · 示例科技").click()
        expect(overview.locator("tbody tr")).to_have_count(2)
        expect(second_column).to_be_visible()
        page.get_by_role("button", name="岗位推荐", exact=True).click()
        expect(page).to_have_url(base_url + "/roles")
        page.goto(base_url + "/roles/" + ROLE)
        page.get_by_role("link", name="后端工程师", exact=True).click()
        back = page.get_by_role("link", name="返回岗位对照", exact=True)
        expect(back).to_have_attribute("href", "/roles/" + ROLE)
        back.click()
        page.get_by_role("link", name="设置面试准备", exact=True).click()
        page.get_by_role("link", name="查看个人背景", exact=True).click()
        setup_return = page.get_by_role("link", name="返回面试准备", exact=True)
        expect(setup_return).to_have_attribute("href", "/research/new?roleId=" + ROLE)
        setup_return.click()
        expect(page.get_by_role("link", name="查看岗位对照", exact=True)).to_be_visible()
        page.goto(base_url + "/profile?comparisonRole=https%3A%2F%2Fexample.invalid")
        expect(page.get_by_role("link", name="返回岗位对照", exact=True)).to_have_count(0)
        assert not errors, errors

        mobile_errors = []
        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.on("pageerror", lambda error: mobile_errors.append(str(error)))
        mobile.route("http://127.0.0.1:8000/**", api)
        mobile.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        mobile.route("https://fonts.gstatic.com/**", lambda route: route.abort())
        mobile.goto(base_url + "/roles/" + ROLE)
        expect(mobile.get_by_role("heading", name="平台工程师 · 示例科技")).to_be_visible()
        mobile.get_by_role("button", name="查看岗位原文").click()
        mobile_drawer = mobile.get_by_role("dialog", name="岗位原文")
        expect(mobile_drawer).to_be_visible()
        assert mobile_drawer.locator(".role-source-meta").evaluate(
            """(metadata) => {
                const bounds = metadata.parentElement.getBoundingClientRect();
                return Array.from(metadata.querySelectorAll("dt, dd")).every((field) => {
                    const box = field.getBoundingClientRect();
                    return box.width > 0 && box.left >= bounds.left && box.right <= bounds.right
                        && field.scrollWidth <= field.clientWidth + 1;
                });
            }"""
        ), "every source metadata label and value must fit in the mobile drawer"
        expect(mobile_drawer.locator(".role-source-selected")).to_have_count(0)
        expect(mobile_drawer.locator(".role-source-line").first.locator("pre")).to_have_text(
            "公司介绍"
        )
        mobile.screenshot(path=str(args.output / "S04-mobile-390-drawer.png"))
        mobile.get_by_role("dialog", name="岗位原文").get_by_role("button", name="关闭").click()
        mobile_row = mobile.locator(".role-requirement-row").first
        mobile_row.get_by_text("编辑我的情况", exact=True).click()
        expect(mobile_row.get_by_role("textbox")).to_have_value("维护过任务队列")
        mobile_row.scroll_into_view_if_needed()
        assert mobile_row.locator("form").evaluate(
            "(form) => form.scrollWidth <= form.clientWidth + 1"
        ), "the self-report editor must fit at 390px"
        mobile.screenshot(path=str(args.output / "S04-mobile-390-self-report.png"))

        assert not mobile_errors, mobile_errors
        print(
            "PASS fixture UI: S04 source drawer, self-report replay and reload, desktop and 390px mobile"
        )
    finally:
        browser.close()
