"""Fixture-only preferences/privacy UI QA; never calls the live API or database.

Uses an already running Next server and headless Edge. Runtime artifacts are
written only under the supplied output directory. Not a full-stack E2E test.
"""

import argparse
import copy
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--base-url", default="http://127.0.0.1:3100")
parser.add_argument("--output", type=Path, default=Path(".local/preferences-browser-qa"))
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
base = args.base_url.rstrip("/")
ROLE_ID = "00000000-0000-4000-8000-000000000001"
stamp = "2026-11-16T08:00:00Z"
prefs = {
    "revision": 0,
    "time_budget_seconds": 600,
    "timezone": "Asia/Shanghai",
    "reminders": {"questions": False, "results": False, "interrupted": False},
    "learning_updates": {"enabled": False, "notify_new": False},
    "updated_at": None,
}
mode = {"get": "ok", "put": "ok", "accept": True}
calls, held, errors, checks = [], [], [], []
manual_result = {
    "provider": "github-public-repositories",
    "role_id": ROLE_ID,
    "role_revision": 1,
    "profile_revision": 1,
    "topic": "Python",
    "checked_at": stamp,
    "incomplete": False,
    "items": [
        {
            "title": "example/python-guide",
            "url": "https://github.com/example/python-guide",
            "description": "上次查找的学习资料",
            "language": "Python",
            "updated_at": stamp,
            "saved": False,
        }
    ],
}
preview_text = (
    '# Python 准备指南\n\n<img src="javascript:void(0)">\n\n' + "a" * 300 + "\n\n## 完整正文末尾"
)
role = {
    "id": ROLE_ID,
    "revision": 1,
    "title": "后端开发工程师",
    "company": "示例公司",
    "location": "上海",
    "source_kind": "manual",
    "source_url": None,
    "description": "熟悉 Python 和 PostgreSQL",
    "content_sha256": "a" * 64,
    "created_at": stamp,
    "archived": False,
}
context = {
    "schema_version": "role-preparation-context-v1",
    "role": role,
    "profile": {"revision": 1, "content_sha256": "b" * 64},
    "comparison": {
        "schema_version": "role-profile-comparison-v1",
        "role_id": ROLE_ID,
        "role_revision": 1,
        "role_sha256": "a" * 64,
        "profile_revision": 1,
        "profile_sha256": "b" * 64,
        "requirements": [
            {
                "line": 1,
                "text": role["description"],
                "status": "not_mentioned",
                "profile_entries": [],
            }
        ],
        "interpretation": "not_mentioned_means_unknown",
    },
}
reminder_items = [
    {"task_id": ROLE_ID, "goal": "后端岗位面试准备", "updated_at": stamp, "kind": "questions"},
    {"task_id": ROLE_ID, "goal": "后端岗位面试准备", "updated_at": stamp, "kind": "results"},
    {"task_id": ROLE_ID, "goal": "后端岗位面试准备", "updated_at": stamp, "kind": "interrupted"},
]


def api(route):
    req = route.request
    path = urlsplit(req.url).path
    if path == "/v1/preferences":
        if req.method == "GET":
            if mode["get"] == "hold":
                held.append(route)
            elif mode["get"] == "fail":
                route.fulfill(status=503, json={})
            else:
                response_prefs = copy.deepcopy(prefs)
                if response_prefs["revision"] == 0:
                    response_prefs.pop("reminders")
                route.fulfill(json=response_prefs)
            return
        if req.method == "PUT":
            body = req.post_data_json
            calls.append(copy.deepcopy(body))
            if mode["put"] != "ok":
                route.fulfill(status=int(mode["put"]), json={})
                return
            assert set(body) == {
                "expected_revision",
                "time_budget_seconds",
                "timezone",
                "reminders",
                "learning_updates",
            }
            assert body["expected_revision"] == prefs["revision"]
            prefs.update(
                revision=prefs["revision"] + 1,
                time_budget_seconds=body["time_budget_seconds"],
                timezone=body["timezone"],
                reminders=copy.deepcopy(body["reminders"]),
                learning_updates=copy.deepcopy(body["learning_updates"]),
                updated_at=stamp,
            )
            route.fulfill(json=prefs)
            return
    if path == "/v1/sources":
        query = parse_qs(urlsplit(req.url).query)
        offset = int(query["offset"][0])
        if query.get("q") == ["故障"]:
            route.fulfill(status=503, json={})
            return
        items = (
            []
            if query.get("q") == ["不存在"]
            else [
                {
                    "id": ROLE_ID,
                    "display_name": "第二页资料.md" if offset else "私有练习说明.md",
                    "kind": "repository",
                    "url": "https://github.com/example/catalog",
                    "access_scope": "private",
                    "status": "active",
                    "updated_at": stamp,
                    "active_version": None,
                }
            ]
        )
        route.fulfill(
            json={
                "items": items,
                "total": 26 if items else 0,
                "limit": 25,
                "offset": offset,
                "kinds": [{"kind": "repository", "count": 26}],
            }
        )
        return
    if path == "/v1/learning-resources/automatic":
        enabled = prefs["learning_updates"]["enabled"]
        result = {
            "provider": "github-public-repositories",
            "role_id": ROLE_ID,
            "role_revision": 1,
            "profile_revision": 1,
            "topic": "Python",
            "checked_at": stamp,
            "incomplete": False,
            "items": [
                {
                    "title": "example/python-guide",
                    "url": "https://github.com/example/python-guide",
                    "description": "示例资料",
                    "language": "Python",
                    "updated_at": stamp,
                    "saved": False,
                }
            ],
        }
        route.fulfill(
            json={
                "status": "ready" if enabled else "disabled",
                "result": result if enabled else None,
                "new_count": int(prefs["learning_updates"]["notify_new"]),
            }
        )
        return
    if path == "/v1/roles":
        route.fulfill(json=[role])
        return
    if path.startswith("/v1/saved-resources/") and req.method == "PUT":
        record = req.post_data_json
        assert record.pop("expected_revision") == 0
        assert record["url"] == "https://github.com/example/python-guide"
        assert record["tags"] == ["Python"]
        route.fulfill(
            status=201,
            json={
                **record,
                "id": path.rsplit("/", 1)[-1],
                "revision": 1,
                "created_at": stamp,
                "updated_at": stamp,
                "file_name": None,
                "file_content_type": None,
                "file_size": None,
                "file_sha256": None,
                "file_deleted_at": None,
                "file_available": False,
            },
        )
        return
    if path == "/v1/learning-resources/dismissals":
        assert req.method == "POST"
        payload = req.post_data_json
        assert payload["url"] == "https://github.com/example/python-guide"
        mode["dismissed"] = payload["dismissed"]
        route.fulfill(status=204)
        return
    if path == f"/v1/learning-resources/context/{ROLE_ID}":
        current = {**manual_result, "items": []} if mode.get("dismissed") else manual_result
        route.fulfill(
            json={
                "provider": "github-public-repositories",
                "role_id": ROLE_ID,
                "role_revision": 1,
                "profile_revision": 1,
                "topics": ["Python", "Redis"],
                "recent_results": [current] if mode.get("recent_lookup") else [],
            }
        )
        return
    if path == "/v1/learning-resources/discover":
        assert req.method == "POST"
        mode["lookup_count"] = mode.get("lookup_count", 0) + 1
        route.fulfill(status=429, json={})
        return
    if path == "/v1/learning-resources/preview":
        assert req.method == "POST"
        assert req.post_data_json == {
            "role_id": ROLE_ID,
            "topic": "Python",
            "repository": "example/python-guide",
        }
        if mode.get("preview_error"):
            route.fulfill(status=503, json={})
        else:
            route.fulfill(
                json={
                    "repository": "example/python-guide",
                    "blob_sha": "a" * 40,
                    "markdown": preview_text,
                    "source_url": "https://github.com/example/python-guide/blob/main/README.md",
                }
            )
        return
    if path == "/v1/research-tasks/overview":
        route.fulfill(json={"current": None, "waiting": [], "results": []})
        return
    if path == "/v1/task-reminders":
        route.fulfill(
            json={"items": [item for item in reminder_items if prefs["reminders"][item["kind"]]]}
        )
        return
    if path.endswith("/preparation-context"):
        route.fulfill(json=context)
        return
    if path == f"/v1/research-tasks/{ROLE_ID}/report":
        cid = "00000000-0000-4000-8000-000000000050"
        route.fulfill(
            json={
                "body_json": {
                    "schema_version": "research-report-v1",
                    "adapter": "deterministic-copy-v1",
                    "goal": "其他设备的准备成果",
                    "unknowns": [],
                    "claims": [
                        {
                            "id": cid,
                            "type": "fact",
                            "review_status": "verified",
                            "text": "A source statement",
                            "citation_ids": [cid],
                        }
                    ],
                },
                "citations": [
                    {
                        "claim_id": cid,
                        "ordinal": 0,
                        "source_id": ROLE_ID,
                        "source_version_id": ROLE_ID,
                        "chunk_id": cid,
                        "quote": "A source statement",
                        "locator_json": {
                            "source": {
                                "path": "checkpoint.md",
                                "commit_sha": "a" * 40,
                                "repository_uri": "https://github.com/example/catalog",
                            },
                            "line_start": 1,
                            "line_end": 2,
                        },
                    }
                ],
            }
        )
        return
    if path in ("/v1/research-tasks", "/v1/research-results"):
        route.fulfill(
            json={
                "items": [
                    {
                        "task_id": ROLE_ID,
                        "goal": "后端岗位面试准备",
                        "status": "succeeded",
                        "current_run_id": None,
                        "created_at": stamp,
                        "updated_at": stamp,
                        "completed_at": stamp,
                        "report_available": True,
                        "task_kind": "interview_preparation",
                        "role_id": ROLE_ID,
                        "role_title": role["title"],
                        "role_company": role["company"],
                        "deliverables": ["gap_report"],
                        "generation": 1,
                        "report_revision": 1,
                    }
                ],
                "next_cursor": None,
            }
        )
        return
    # Fail closed: no other live API is allowed during browser fixtures.
    route.fulfill(status=503, json={})


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(15000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        alert = page.locator("main").get_by_role("alert")
        page.on("dialog", lambda dialog: dialog.accept() if mode["accept"] else dialog.dismiss())
        page.route("http://127.0.0.1:8000/**", api)
        page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        page.route("https://fonts.gstatic.com/**", lambda route: route.abort())

        page.goto(base + "/settings/preferences")
        page.wait_for_load_state("networkidle")
        save = page.get_by_role("button", name="保存偏好", exact=True)
        short = page.get_by_role("radio", name="10 分钟", exact=True)
        long = page.get_by_role("radio", name="20 分钟", exact=True)
        zone = page.get_by_label("时区", exact=True)
        questions = page.get_by_role("checkbox", name="需要我补充信息", exact=True)
        results = page.get_by_role("checkbox", name="准备成果已生成", exact=True)
        interrupted = page.get_by_role("checkbox", name="任务中断", exact=True)
        auto = page.get_by_role("checkbox", name="自动检查学习资料", exact=True)
        notify = page.get_by_role("checkbox", name="发现新资料时在工作台提醒", exact=True)
        expect(short).to_be_checked()
        expect(questions).not_to_be_checked()
        expect(results).not_to_be_checked()
        expect(interrupted).not_to_be_checked()
        expect(save).to_be_disabled()
        expect(auto).not_to_be_checked()
        expect(notify).to_be_disabled()
        long.check()
        zone.select_option("UTC")
        questions.check()
        results.check()
        interrupted.check()
        auto.check()
        notify.check()
        assert not calls
        save.click()
        expect(page.get_by_role("status").filter(has_text="使用偏好已保存")).to_be_visible()
        assert prefs["time_budget_seconds"] == 1200 and prefs["timezone"] == "UTC"
        assert all(prefs["reminders"].values())
        assert prefs["learning_updates"] == {"enabled": True, "notify_new": True}
        page.reload()
        expect(long).to_be_checked()
        expect(zone).to_have_value("UTC")
        expect(questions).to_be_checked()
        expect(results).to_be_checked()
        expect(interrupted).to_be_checked()
        expect(auto).to_be_checked()
        expect(notify).to_be_checked()
        checks.append("explicit_save_and_reload_with_reminders")

        page.goto(base + "/")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("heading", name="任务提醒", exact=True)).to_be_visible()
        assert (
            page.get_by_role("link", name="补充信息", exact=True).get_attribute("href")
            == f"/research/{ROLE_ID}"
        )
        assert (
            page.get_by_role("link", name="查看成果", exact=True).get_attribute("href")
            == f"/research/{ROLE_ID}/report"
        )
        assert (
            page.get_by_role("link", name="查看恢复", exact=True).get_attribute("href")
            == f"/research/{ROLE_ID}/recovery"
        )
        checks.append("workspace_reminders_and_destination_links")

        expect(page.get_by_text("自动检查发现 1 项新的学习资料")).to_be_visible()
        page.get_by_role("link", name="查看资料", exact=True).click()
        expect(page).to_have_url(base + "/sources")
        expect(page.get_by_text("checkpoint.md", exact=True)).to_be_visible()
        expect(page.get_by_role("link", name="后端岗位面试准备", exact=True)).to_have_attribute(
            "href", f"/research/{ROLE_ID}/sources"
        )
        expect(page.get_by_role("link", name="example/python-guide", exact=True)).to_be_visible()
        expect(page.get_by_text("自动检查 · 1 项", exact=False)).to_be_visible()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(args.output / f"S13-automatic-{width}.png"), full_page=True)
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.get_by_role("button", name="加入收藏", exact=True).click()
        expect(page.get_by_role("button", name="已收藏", exact=True)).to_be_disabled()
        checks.append("automatic_learning_opt_in_overview_and_source_result")

        mode["recent_lookup"] = True
        page.reload(wait_until="networkidle")
        expect(page.get_by_text("上次查找的学习资料", exact=True)).to_be_visible()
        assert mode.get("lookup_count", 0) == 0
        expect(page.get_by_text("自动检查 · 1 项", exact=False)).to_have_count(0)
        page.get_by_role("button", name="查找资料", exact=True).click()
        expect(page.get_by_role("alert").filter(has_text="检索过于频繁")).to_be_visible()
        expect(page.get_by_text("上次查找的学习资料", exact=True)).to_be_visible()
        assert mode["lookup_count"] == 1
        trigger = page.get_by_role("button", name="预览资料 example/python-guide")
        drawer = page.get_by_role("dialog", name="README 预览")
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 900})
            trigger.focus()
            page.keyboard.press("Enter")
            expect(drawer.get_by_role("button", name="关闭")).to_be_focused()
            readme = drawer.get_by_role("article", name="README 正文", exact=True)
            expect(readme.get_by_role("heading", name="Python 准备指南")).to_be_visible()
            expect(readme.get_by_role("heading", name="完整正文末尾")).to_be_visible()
            expect(readme.locator("img")).to_have_count(0)
            expect(drawer.get_by_role("link", name="打开原仓库")).to_have_attribute(
                "href", "https://github.com/example/python-guide"
            )
            assert drawer.evaluate("node => node.scrollWidth <= node.clientWidth")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(args.output / f"S13-readme-{width}.png"))
            page.keyboard.press("Escape")
            expect(drawer).to_have_count(0)
            expect(trigger).to_be_focused()
        mode["preview_error"] = True
        trigger.click()
        expect(drawer.get_by_role("alert")).to_contain_text("暂时无法读取 README")
        mode["preview_error"] = False
        drawer.get_by_role("button", name="重试预览").click()
        expect(drawer.get_by_role("article", name="README 正文", exact=True)).to_be_visible()
        drawer.get_by_role("button", name="关闭").click()
        page.get_by_role("button", name="加入收藏", exact=True).click()
        expect(page.get_by_role("button", name="已收藏", exact=True)).to_be_disabled()
        page.set_viewport_size({"width": 1440, "height": 1000})
        checks.append("recent_learning_restores_without_search_and_readme_preview_is_responsive")

        resource = page.get_by_role("link", name="example/python-guide", exact=True)
        dismiss = page.get_by_role(
            "button", name="将 example/python-guide 标记为不感兴趣", exact=True
        )
        undo = page.get_by_role("button", name="撤销隐藏 example/python-guide", exact=True)
        dismiss.click()
        expect(resource).to_have_count(0)
        undo.click()
        expect(resource).to_be_visible()

        dismiss.click()
        expect(resource).to_have_count(0)
        direction = page.get_by_role("combobox", name="准备方向", exact=True)
        direction.select_option("Redis")
        direction.select_option("Python")
        expect(page.get_by_text("候选资料已全部隐藏", exact=True)).to_be_visible()
        expect(resource).to_have_count(0)
        page.reload(wait_until="networkidle")
        expect(page.get_by_text("暂无匹配资料", exact=True)).to_be_visible()
        expect(resource).to_have_count(0)
        checks.append("confirmed_dismissal_survives_topic_switch_and_reload")

        catalog = page.locator(".source-catalog")
        catalog.get_by_text("查阅资料目录", exact=True).click()
        expect(catalog.get_by_text("私有练习说明.md", exact=True)).to_be_visible()
        catalog.get_by_label("可见范围").select_option("private")
        expect(catalog.get_by_text("私有练习说明.md", exact=True)).to_be_visible()
        catalog.get_by_role("button", name="下一页").click()
        expect(catalog.get_by_text("第二页资料.md", exact=True)).to_be_visible()
        search = catalog.get_by_role("searchbox", name="资料名称")
        search.fill("故障")
        catalog.get_by_role("button", name="搜索目录").click()
        expect(catalog.get_by_role("alert")).to_contain_text("资料目录暂时无法读取")
        search.fill("不存在")
        catalog.get_by_role("button", name="搜索目录").click()
        expect(catalog.get_by_text("找不到符合条件的资料", exact=True)).to_be_visible()
        search.fill("")
        catalog.get_by_role("button", name="搜索目录").click()
        expect(catalog.get_by_text("私有练习说明.md", exact=True)).to_be_visible()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert catalog.evaluate("(node) => node.scrollWidth <= node.clientWidth + 1")
            catalog.screenshot(path=str(args.output / f"S13-catalog-{width}.png"))
        page.set_viewport_size({"width": 1440, "height": 1000})
        checks.append("source_catalog_self_scope_filter_pagination_and_recovery")

        query = f"?roleId={ROLE_ID}&draftId={ROLE_ID}"
        with page.expect_request(
            lambda request: (
                urlsplit(request.url).path == "/v1/research-results"
                and parse_qs(urlsplit(request.url).query).get("role_id") == [ROLE_ID]
            )
        ):
            page.goto(base + "/sources" + query)
        expect(page.get_by_text("checkpoint.md", exact=True)).to_be_visible()
        expect(
            page.locator(".learning-controls").get_by_role("combobox", name="目标岗位", exact=True)
        ).to_have_value(ROLE_ID)
        tabs = page.get_by_role("navigation", name="学习资料", exact=True)
        tabs.get_by_role("link", name="我的收藏").click()
        expect(page).to_have_url(base + "/sources/saved" + query)
        expect(page.get_by_role("link", name="返回准备草案")).to_have_attribute(
            "href", f"/research/new?draftId={ROLE_ID}"
        )
        expect(tabs.get_by_role("link", name="系统查找")).to_have_attribute(
            "href", "/sources" + query
        )
        checks.append("role_learning_and_draft_return_across_tabs")

        page.goto(base + "/settings/preferences")
        page.wait_for_load_state("networkidle")
        page.get_by_role("button", name="恢复默认").click()
        expect(short).to_be_checked()
        expect(questions).not_to_be_checked()
        expect(results).not_to_be_checked()
        expect(interrupted).not_to_be_checked()
        expect(auto).not_to_be_checked()
        expect(notify).to_be_disabled()
        assert prefs["time_budget_seconds"] == 1200
        mode["put"] = "503"
        save.click()
        expect(alert).to_contain_text("已保留你的选择")
        expect(short).to_be_checked()
        expect(save).to_be_enabled()
        page.screenshot(path=str(args.output / "save-error.png"), full_page=True)
        checks.append("restore_requires_save_and_failure_preserves_input")

        mode["put"] = "409"
        save.click()
        expect(alert).to_contain_text("其他位置更新")
        long.check()
        zone.select_option("Asia/Tokyo")
        expect(save).to_be_disabled()
        count = len(calls)
        mode["accept"] = False
        page.get_by_role("button", name="重新读取").click()
        expect(zone).to_have_value("Asia/Tokyo")
        mode["accept"] = True
        page.get_by_role("button", name="重新读取").click()
        expect(zone).to_have_value("UTC")
        expect(questions).to_be_checked()
        expect(results).to_be_checked()
        expect(interrupted).to_be_checked()
        assert len(calls) == count
        checks.append("conflict_cannot_be_bypassed_and_reload_is_confirmed")

        short.check()
        mode["accept"] = False
        page.get_by_role("navigation", name="设置分类").get_by_role(
            "link", name="数据与隐私"
        ).click()
        expect(page).to_have_url(base + "/settings/preferences")
        mode["accept"] = True
        page.get_by_role("navigation", name="设置分类").get_by_role(
            "link", name="数据与隐私"
        ).click()
        expect(page).to_have_url(base + "/settings/privacy")
        checks.append("dirty_link_navigation_cancel_and_confirm")

        page.evaluate("""() => {
            localStorage.setItem('cr.workspace.profile-facts.v1', 'fixture');
            localStorage.setItem('cr.workspace.pending-role.v1', 'fixture');
            localStorage.setItem('unrelated', 'keep');
            sessionStorage.setItem('cr.research-task-id', 'fixture');
        }""")
        page.reload()
        expect(page.get_by_role("heading", name="数据与隐私", exact=True)).to_be_visible()
        page.get_by_role("button", name="清理旧版背景草稿", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role("button", name="取消", exact=True)).to_be_focused()
        page.keyboard.press("Escape")
        expect(dialog).not_to_be_visible()
        page.get_by_role("button", name="清理上述全部记录").click()
        dialog.get_by_role("button", name="确认清理", exact=True).click()
        expect(page.get_by_role("status").filter(has_text="已清理所选")).to_be_visible()
        assert page.evaluate("localStorage.getItem('cr.workspace.pending-role.v1')") is None
        assert page.evaluate("sessionStorage.getItem('cr.research-task-id')") is None
        assert page.evaluate("localStorage.getItem('unrelated')") == "keep"
        assert len(calls) == count
        page.evaluate("""() => {
            localStorage.setItem('cr.workspace.profile-facts.v1', 'fixture');
            Storage.prototype.removeItem = () => { throw new Error('storage denied'); };
        }""")
        page.reload()
        page.evaluate(
            "() => { Storage.prototype.removeItem = () => { throw new Error('storage denied'); }; }"
        )
        page.get_by_role("button", name="清理旧版背景草稿", exact=True).click()
        dialog.get_by_role("button", name="确认清理", exact=True).click()
        expect(alert.filter(has_text="未能清理")).to_be_visible()
        checks.append("precise_local_cleanup_failure_and_keyboard_dialog")

        mode["get"] = "fail"
        page.goto(base + "/settings")
        expect(alert).to_contain_text("无法读取")
        expect(page.locator("form")).to_have_count(0)
        mode["get"] = "ok"
        page.get_by_role("button", name="重新读取").click()
        expect(long).to_be_checked()
        expect(questions).to_be_checked()
        checks.append("load_failure_retry")

        for width in (1440, 900, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            for route_name, route_path in (
                ("preferences", "/settings/preferences"),
                ("privacy", "/settings/privacy"),
            ):
                page.goto(base + route_path)
                page.wait_for_load_state("networkidle")
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= window.innerWidth + 1"
                ), (route_name, width)
                if route_name == "privacy" and width == 900:
                    export_action = page.locator(".settings-data-action").first
                    content_box = export_action.locator(":scope > div").bounding_box()
                    button_box = export_action.get_by_role("button").bounding_box()
                    assert content_box and button_box
                    assert button_box["y"] >= content_box["y"] + content_box["height"]
                page.screenshot(path=str(args.output / f"{route_name}-{width}.png"), full_page=True)
        checks.append("responsive_1440_900_390_no_overflow")

        page.set_viewport_size({"width": 1440, "height": 1000})
        page.goto(base + "/research/new?roleId=" + ROLE_ID)
        expect(page.get_by_role("radio", name="20 分钟 较长任务")).to_be_checked()
        mode["get"] = "hold"
        page.reload()
        expect(page.get_by_role("radio", name="10 分钟 较短任务")).to_be_visible()
        page.get_by_role("radio", name="20 分钟 较长任务").check()
        page.get_by_role("radio", name="10 分钟 较短任务").check()
        for route in held:
            route.fulfill(json=prefs)
        held.clear()
        expect(page.get_by_role("radio", name="10 分钟 较短任务")).to_be_checked()
        mode["get"] = "fail"
        page.reload()
        expect(page.get_by_role("status").filter(has_text="默认时长读取失败")).to_be_visible()
        expect(page.get_by_role("button", name="生成任务方案")).to_be_enabled()
        checks.append("creation_default_late_response_and_failure")

        mode["get"] = "ok"
        prefs["timezone"] = "UTC"
        page.goto(base + "/research/history")
        expect(page.get_by_role("cell", name="2026/11/16 08:00", exact=True)).to_be_visible()
        prefs["timezone"] = "Asia/Shanghai"
        page.reload()
        expect(page.get_by_role("cell", name="2026/11/16 16:00", exact=True)).to_be_visible()
        page.goto(base + "/results")
        expect(page.get_by_role("cell", name="2026/11/16 16:00", exact=True)).to_be_visible()
        mode["get"] = "fail"
        page.reload()
        expect(page.get_by_text("偏好暂不可读取", exact=False)).to_be_visible()
        expect(page.get_by_role("cell", name="2026/11/16 16:00", exact=True)).to_be_visible()
        checks.append("task_and_result_saved_timezone_and_fallback")
        assert not errors, errors
        print(
            json.dumps(
                {
                    "result": "PASS",
                    "fixture_only": True,
                    "checks": checks,
                    "put_count": len(calls),
                    "page_errors": errors,
                },
                ensure_ascii=False,
            )
        )
        (args.output / "result.json").write_text(
            json.dumps(
                {
                    "result": "PASS",
                    "fixture_only": True,
                    "checks": checks,
                    "put_count": len(calls),
                    "page_errors": errors,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    finally:
        browser.close()
