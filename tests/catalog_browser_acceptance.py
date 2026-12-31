"""Explicit fixture browser QA, no live API/DB calls."""

import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright

out = Path(".local/catalog-browser-qa")
out.mkdir(parents=True, exist_ok=True)
base = os.getenv("CATALOG_WEB_ORIGIN", "http://127.0.0.1:3017")
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, channel="msedge")
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.route("https://fonts.googleapis.com/**", lambda r: r.abort())
        page.route("https://fonts.gstatic.com/**", lambda r: r.abort())
        state = {"fail": True, "requests": []}

        def item(n, status="running", available=False):
            return {
                "task_id": f"00000000-0000-4000-8000-{n:012d}",
                "goal": f"后端工程师面试准备 {n}",
                "status": status,
                "current_run_id": None,
                "created_at": "2026-11-15T12:00:00Z",
                "updated_at": "2026-11-15T12:00:00Z",
                "completed_at": "2026-11-15T12:00:00Z" if status == "partial" else None,
                "report_available": available,
                "task_kind": "interview_preparation",
                "role_id": "00000000-0000-4000-8000-000000000099",
                "role_title": "后端工程师",
                "role_company": "示例公司",
                "deliverables": ["gap_report"],
                "generation": 2,
                "report_revision": (2 if n == 5 else 1) if available else None,
            }

        archived_role = {
            "id": item(1)["role_id"],
            "title": "验收示例 · Python 服务端工程师",
            "company": "示例公司",
            "location": None,
            "source_kind": "manual",
            "source_url": None,
            "description": "熟悉后端开发",
            "revision": 2,
            "content_sha256": "a" * 64,
            "created_at": item(1)["created_at"],
            "archived": True,
        }

        def api(route):
            parsed = urlparse(route.request.url)
            qs = parse_qs(parsed.query)
            state["requests"].append((parsed.path, qs))
            if parsed.path == "/v1/roles":
                route.fulfill(json=[archived_role] if qs.get("archived") == ["true"] else [])
            elif parsed.path not in ("/v1/research-tasks", "/v1/research-results") or state["fail"]:
                route.fulfill(status=503, json={})
            elif parsed.path.endswith("research-results"):
                route.fulfill(
                    json={
                        "items": [
                            item(3, "partial", False),
                            item(4, "partial", True),
                            item(5, "succeeded", True),
                        ],
                        "next_cursor": None,
                    }
                )
            elif qs.get("query") == ["backend"]:
                route.fulfill(json={"items": [item(2, "waiting_user")], "next_cursor": None})
            elif qs.get("query"):
                route.fulfill(json={"items": [], "next_cursor": None})
            elif qs.get("status") == ["failed"]:
                route.fulfill(json={"items": [item(6, "failed")], "next_cursor": None})
            elif qs.get("status"):
                route.fulfill(json={"items": [item(2, "waiting_user")], "next_cursor": None})
            else:
                route.fulfill(
                    json={
                        "items": [item(2) if qs.get("cursor") else item(1)],
                        "next_cursor": None if qs.get("cursor") else "next-page",
                    }
                )

        page.route("http://127.0.0.1:8000/**", api)
        page.goto(base + "/research/history")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("alert").filter(has_text="暂时无法读取记录")).to_be_visible()
        expect(page.get_by_text("开始你的第一项面试准备", exact=True)).to_have_count(0)
        state["fail"] = False
        page.get_by_role("button", name="重试读取", exact=True).click()
        expect(page.get_by_text("后端工程师面试准备 1", exact=True)).to_be_visible()
        nav = page.get_by_role("navigation", name="主导航")
        expect(nav.locator("[aria-current=page]")).to_have_count(1)
        expect(nav.locator("[aria-current=page]")).to_have_text("准备任务")
        assert page.locator(".rail").bounding_box()["width"] == 224
        page.get_by_role("button", name="加载更多").click()
        expect(page.get_by_text("后端工程师面试准备 2", exact=True)).to_be_visible()
        page.screenshot(path=str(out / "tasks-desktop.png"), full_page=True)
        page.get_by_label("搜索准备任务", exact=True).fill("SQL & API")
        page.get_by_role("button", name="搜索", exact=True).click()
        expect(page.get_by_text("没有符合条件的记录", exact=True)).to_be_visible()
        assert state["requests"][-1][1]["query"] == ["SQL & API"]
        page.get_by_label("搜索准备任务", exact=True).fill("")
        page.get_by_role("button", name="搜索", exact=True).click()
        page.get_by_label("按状态筛选", exact=True).select_option("waiting_user")
        page.get_by_label("按岗位筛选", exact=True).select_option(
            label=f"{archived_role['title']} · 示例公司（已归档）", timeout=5000
        )
        expect(page.get_by_text("后端工程师面试准备 2", exact=True)).to_be_visible()
        expect(page.get_by_text("后端工程师面试准备 1", exact=True)).to_have_count(0)
        page.get_by_label("搜索准备任务", exact=True).fill("backend")
        page.get_by_role("button", name="搜索", exact=True).click()
        page.get_by_label("按任务类型筛选", exact=True).select_option("interview_preparation")
        page.get_by_label("开始日期", exact=True).fill("2026-11-01")
        page.get_by_label("结束日期", exact=True).fill("2026-11-30")
        expect(page.get_by_role("link", name="后端工程师面试准备 2", exact=True)).to_be_visible()
        filtered = parse_qs(urlparse(page.url).query)
        assert filtered == {
            "query": ["backend"],
            "status": ["waiting_user"],
            "role_id": [archived_role["id"]],
            "task_kind": ["interview_preparation"],
            "date_from": ["2026-11-01"],
            "date_to": ["2026-11-30"],
        }
        page.get_by_role("link", name="后端工程师面试准备 2", exact=True).click()
        page.wait_for_url("**/research/00000000-0000-4000-8000-000000000002?history=*")
        detail_history = parse_qs(parse_qs(urlparse(page.url).query)["history"][0])
        assert detail_history == filtered
        assert "deliverable" not in detail_history
        page.locator("main").get_by_role("link", name="任务方案", exact=True).click()
        page.wait_for_url("**/research/00000000-0000-4000-8000-000000000002/plan?history=*")
        assert parse_qs(parse_qs(urlparse(page.url).query)["history"][0]) == filtered
        page.locator("main").get_by_role("link", name="返回准备任务", exact=True).click()
        page.wait_for_url("**/research/history?query=backend&status=waiting_user&role_id=*")
        assert parse_qs(urlparse(page.url).query) == filtered
        expect(page.get_by_label("搜索准备任务", exact=True)).to_have_value("backend")
        expect(page.get_by_label("按状态筛选", exact=True)).to_have_value("waiting_user")
        expect(page.get_by_label("按任务类型筛选", exact=True)).to_have_value(
            "interview_preparation"
        )
        expect(page.get_by_label("开始日期", exact=True)).to_have_value("2026-11-01")
        expect(page.get_by_label("结束日期", exact=True)).to_have_value("2026-11-30")
        expect(page.get_by_role("link", name="后端工程师面试准备 2", exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_label("搜索准备任务", exact=True)).to_have_value("backend")
        expect(page.get_by_label("按状态筛选", exact=True)).to_have_value("waiting_user")
        expect(page.get_by_label("按任务类型筛选", exact=True)).to_have_value(
            "interview_preparation"
        )
        expect(page.get_by_role("link", name="后端工程师面试准备 2", exact=True)).to_be_visible()
        nav.get_by_role("link", name="我的成果", exact=True).click()
        page.wait_for_url("**/results", timeout=45000)
        expect(page.get_by_role("heading", name="我的成果", exact=True)).to_be_visible(
            timeout=30000
        )
        expect(page.get_by_text("成果暂不可读取", exact=True)).to_be_visible()
        expect(page.get_by_text("v1 部分成果", exact=True)).to_be_visible()
        expect(page.get_by_text("v2 已生成", exact=True)).to_be_visible()
        expect(page.get_by_role("link", name="阅读成果", exact=True)).to_have_count(2)
        expect(nav.locator("[aria-current=page]")).to_have_text("我的成果")
        date_from = page.get_by_label("开始日期")
        date_to = page.get_by_label("结束日期")
        from_box = date_from.bounding_box()
        to_box = date_to.bounding_box()
        assert from_box and to_box
        assert abs(from_box["y"] - to_box["y"]) <= 10, "date range controls must stay together"
        page.screenshot(path=str(out / "results-desktop.png"), full_page=True)

        page.get_by_label("搜索成果", exact=True).fill("后端 & API")
        page.get_by_role("button", name="搜索", exact=True).click()
        page.get_by_label("按状态筛选", exact=True).select_option("partial")
        page.get_by_label("按成果类型筛选", exact=True).select_option("gap_report")
        page.get_by_label("按岗位筛选", exact=True).select_option(
            label=f"{archived_role['title']} · 示例公司（已归档）"
        )
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            report_row = page.get_by_role("row").filter(has_text="后端工程师面试准备 4")
            report_row.get_by_role("link", name="阅读成果", exact=True).click()
            page.wait_for_url("**/research/00000000-0000-4000-8000-000000000004/report?results=*")
            back = page.get_by_role("link", name="返回我的成果", exact=True)
            expect(back).to_be_visible()
            destination = urlparse(back.get_attribute("href"))
            assert destination.path == "/results"
            assert parse_qs(destination.query) == {
                "query": ["后端 & API"],
                "status": ["partial"],
                "role_id": [archived_role["id"]],
                "deliverable": ["gap_report"],
            }
            back.click()
            expect(page.get_by_label("搜索成果", exact=True)).to_have_value("后端 & API")
            expect(page.get_by_label("按状态筛选", exact=True)).to_have_value("partial")
            expect(page.get_by_label("按成果类型筛选", exact=True)).to_have_value("gap_report")
            expect(page.get_by_label("按岗位筛选", exact=True)).to_have_value(archived_role["id"])
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="清除筛选", exact=True).click()
        page.set_viewport_size({"width": 900, "height": 1000})
        expect(nav.get_by_role("link", name="准备计划", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        from_box = date_from.bounding_box()
        to_box = date_to.bounding_box()
        assert from_box and to_box
        assert abs(from_box["y"] - to_box["y"]) <= 10, (
            "mobile date range controls must stay together"
        )
        page.screenshot(path=str(out / "results-tablet.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("button", name="展开导航", exact=True).click()
        expect(nav.get_by_role("link", name="准备计划", exact=True)).to_be_visible()
        create_link = nav.get_by_role("link", name="新建准备", exact=True)
        header = page.locator(".topbar").bounding_box()
        create = create_link.bounding_box()
        assert header and create and create["y"] >= header["y"] + header["height"]
        create_link.click(trial=True)
        page.screenshot(path=str(out / "navigation-mobile.png"))
        nav.get_by_role("link", name="我的成果", exact=True).click()
        expect(page.get_by_text("v1 部分成果", exact=True)).to_be_visible()
        expect(page.get_by_text("v2 已生成", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(out / "results-mobile.png"), full_page=True)
        page.get_by_role("button", name="展开导航", exact=True).click()
        nav.get_by_role("link", name="准备任务", exact=True).click()
        expect(page.get_by_role("button", name="展开导航", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="准备任务", exact=True)).to_be_visible()
        title = page.get_by_role("link", name="后端工程师面试准备 1", exact=True)
        expect(title).to_be_visible()
        assert title.get_attribute("href").endswith("000000000001")
        task_action = page.get_by_role("link", name="查看任务", exact=True)
        expect(task_action).to_be_visible()
        box = task_action.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
        expect(page.get_by_role("textbox", name="打开已有任务", exact=True)).to_have_count(0)
        page.get_by_text("按任务 ID 找回", exact=True).click()
        expect(page.get_by_role("form", name="恢复已有任务")).to_be_visible()
        page.get_by_text("按任务 ID 找回", exact=True).click()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.evaluate("window.scrollTo({ top: 0, behavior: 'instant' })")
        page.wait_for_function("scrollY === 0")
        page.screenshot(path=str(out / "tasks-mobile.png"), full_page=True)

        page.get_by_label("按状态筛选", exact=True).select_option("failed")
        failed_task = page.get_by_role("row").filter(has_text="后端工程师面试准备 6")
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 844})
            recovery_link = failed_task.get_by_role("link", name="查看中断与恢复", exact=True)
            expect(recovery_link).to_be_visible()
            recovery_link.click()
            page.wait_for_url("**/research/00000000-0000-4000-8000-000000000006/recovery?history=*")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.locator("main").get_by_role("link", name="准备任务", exact=True).click()
            expect(page.get_by_label("按状态筛选", exact=True)).to_have_value("failed")
            expect(failed_task).to_be_visible()

        drafts_page = browser.new_page(viewport={"width": 1440, "height": 1000})
        draft_id = "00000000-0000-4000-8000-000000000123"
        draft_snapshot = {
            "id": draft_id,
            "digest": "a" * 64,
            "created_at": "2026-11-25T08:00:00Z",
            "snapshot": {
                "schema_version": "interview-preparation-plan-v1",
                "role": {
                    "id": "00000000-0000-4000-8000-000000000001",
                    "revision": 2,
                    "sha256": "a" * 64,
                    "title": "LangGraph 应用工程师",
                    "company": "示例科技",
                    "description": "LangGraph durable execution\ncheckpoint recovery",
                },
                "profile": {
                    "version_id": "00000000-0000-4000-8000-000000000004",
                    "revision": 4,
                    "sha256": "a" * 64,
                },
                "preparation_focus": [
                    {
                        "line": 1,
                        "role_requirement": "LangGraph durable execution",
                        "status": "not_mentioned",
                        "related_background": [],
                    }
                ],
                "deliverables": ["gap_report", "interview_checklist"],
                "time_budget_seconds": 600,
                "generation": {
                    "kind": "deterministic_saved_text_comparison",
                    "external_processing": False,
                    "interpretation": "not_mentioned_means_unknown",
                },
            },
        }

        def drafts_api(route):
            path = urlparse(route.request.url).path
            if path == "/v1/interview-preparation-plans":
                route.fulfill(
                    json=[
                        {
                            "id": draft_id,
                            "role_title": "LangGraph 应用工程师",
                            "created_at": "2026-11-25T08:00:00Z",
                        }
                    ]
                )
            elif path == f"/v1/interview-preparation-plans/{draft_id}":
                route.fulfill(json=draft_snapshot)
            elif path == "/v1/preferences":
                route.fulfill(
                    json={
                        "revision": 0,
                        "time_budget_seconds": 600,
                        "timezone": "Asia/Shanghai",
                        "updated_at": None,
                    }
                )
            elif path == "/v1/research-tasks":
                route.fulfill(json={"items": [item(1)], "next_cursor": None})
            else:
                route.fulfill(status=503, json={})

        drafts_page.route("http://127.0.0.1:8000/**", drafts_api)
        drafts_page.goto(base + "/research/history")
        drafts_page.wait_for_load_state("networkidle")
        draft_link = drafts_page.get_by_role("link", name="继续准备", exact=True)
        expect(draft_link).to_have_attribute("href", f"/research/new?draftId={draft_id}")
        task_table = drafts_page.locator(".task-catalog-table").first
        draft_panel = drafts_page.get_by_role("heading", name="已保存的草案", exact=True).locator(
            "xpath=ancestor::section[1]"
        )
        assert drafts_page.evaluate(
            """([before, after]) => Boolean(
                before.compareDocumentPosition(after) & Node.DOCUMENT_POSITION_FOLLOWING
            )""",
            [task_table.element_handle(), draft_panel.element_handle()],
        )
        drafts_page.set_viewport_size({"width": 390, "height": 844})
        expect(draft_link).to_be_visible()
        assert drafts_page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        drafts_page.screenshot(path=str(out / "drafts-mobile.png"), full_page=True)
        draft_link.click()
        drafts_page.wait_for_url(f"{base}/research/new?draftId={draft_id}")
        expect(
            drafts_page.get_by_role("heading", name="设置本次面试准备", exact=True)
        ).to_be_visible()
        expect(drafts_page.get_by_text("LangGraph 应用工程师", exact=True)).to_be_visible()
        expect(drafts_page.get_by_text("LangGraph durable execution", exact=True)).to_be_visible()
        expect(
            drafts_page.get_by_role("button", name="重试生成任务方案", exact=True)
        ).to_be_visible()
        expect(drafts_page.get_by_role("status")).to_contain_text("草案已保存，尚未开始执行。")
        assert drafts_page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        drafts_page.screenshot(path=str(out / "drafts-mobile-detail.png"), full_page=True)
        drafts_page.close()
        print(
            json.dumps(
                {
                    "result": "PASS",
                    "checks": "error/retry/pagination/search/archived role filter/results availability/recovery entry and return/paired date range/224px rail/tablet labels/mobile navigation/no page overflow/saved draft continuation/detail render",
                    "fixture_only": True,
                }
            )
        )
    finally:
        browser.close()
