"""Fixture-only task navigation, result, and citation drawer UI QA.

Use an existing Next server. All API traffic is intercepted; no live services,
database, or model calls. Screenshots are local runtime evidence, not E2E.
"""

import argparse
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--base-url", default="http://127.0.0.1:3100")
parser.add_argument("--output", type=Path, default=Path(".local/task-workspace-browser-qa"))
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
base = args.base_url.rstrip("/")
TASK = "00000000-0000-4000-8000-000000000001"
RUN = "00000000-0000-4000-8000-000000000002"
checks, errors, unexpected, writes = [], [], [], []
mode = {"status": "running", "plan": "confirmed", "plan_read": True, "activity": "ok"}
activity_reads = []


def activity_event(seq, kind, *, earlier=False):
    return {
        "seq": seq,
        "event_type": kind,
        "run_id": "00000000-0000-4000-8000-000000000003" if earlier else RUN,
        "created_at": f"2026-11-16T01:00:{seq:02d}Z",
    }


source = "https://raw.githubusercontent.com/langchain-ai/langgraph/" + "a" * 40 + "/README.md"
budget = {"max_rounds": 1, "max_results": 3, "timeout_seconds": 600}
report = {
    "body_json": {
        "schema_version": "research-report-v1",
        "adapter": "deterministic-copy-v1",
        "goal": "Python 服务开发面试准备",
        "unknowns": ["当前资料没有覆盖数据库设计。"],
        "claims": [
            {
                "id": "c1",
                "type": "fact",
                "review_status": "verified",
                "text": "这是浏览器测试使用的资料原文。",
                "citation_ids": ["chunk-1"],
            }
        ],
    },
    "citations": [
        {
            "claim_id": "c1",
            "ordinal": 0,
            "source_id": "source-1",
            "source_version_id": "source-version-1",
            "chunk_id": "chunk-1",
            "quote": "这是浏览器测试使用的资料原文。",
            "locator_json": {
                "source": {
                    "repository_uri": "https://github.com/langchain-ai/langgraph",
                    "path": "README.md",
                    "commit_sha": "a" * 40,
                },
                "line_start": 1,
                "line_end": 1,
            },
        }
    ],
}


def api(route):
    req = route.request
    path = urlsplit(req.url).path
    if req.method != "GET":
        writes.append((req.method, path))
        route.fulfill(status=503, json={})
    elif path == f"/v1/research-tasks/{TASK}":
        route.fulfill(
            json={
                "id": TASK,
                "goal": "Python 服务开发面试准备",
                "status": mode["status"],
                "current_run_id": RUN,
                "version": 1,
                "cancel_requested": False,
                "pause_requested": False,
                "generation": 1,
                "run_status": mode["status"],
                "error_code": None,
                "delivery_recovery": None,
            }
        )
    elif path == f"/v1/research-tasks/{TASK}/plan":
        if not mode["plan_read"]:
            route.fulfill(status=503, json={})
            return
        route.fulfill(
            json={
                "task_id": TASK,
                "run_id": RUN,
                "generation": 1,
                "task_status": mode["status"],
                "digest": "a" * 64,
                "snapshot": {
                    "schema_version": "profile-plan-v1",
                    "request": {
                        "goal": "Python 服务开发面试准备",
                        "profile": [
                            {
                                "statement": "Python",
                                "evidence_status": "self_reported",
                                "excerpt": "Python",
                            }
                        ],
                        "job": {
                            "title": "后端工程师",
                            "text": "Python 服务开发",
                            "origin": "user_pasted_text",
                        },
                        "source_urls": [source],
                        "budget": budget,
                    },
                    "plan": {
                        "revision": 1,
                        "status": mode["plan"],
                        "content": {
                            "research_questions": ["Python 服务开发"],
                            "gap_questions": ["数据库设计"],
                            "source_urls": [source],
                            "budget": budget,
                        },
                    },
                },
            }
        )
    elif path == f"/v1/research-tasks/{TASK}/activity":
        before = parse_qs(urlsplit(req.url).query).get("before", [None])[0]
        activity_reads.append(before)
        if mode["activity"] == "error":
            route.fulfill(status=503, json={})
        else:
            items = (
                []
                if mode["activity"] == "empty"
                else (
                    [activity_event(6, "running"), activity_event(5, "plan_confirmed")]
                    if before is None
                    else [
                        activity_event(4, "plan_pending_confirmation"),
                        activity_event(3, "paused", earlier=True),
                    ]
                )
            )
            route.fulfill(
                json={
                    "task_id": TASK,
                    "current_run_id": RUN,
                    "items": items,
                    "next_before": 5 if before is None and items else None,
                }
            )
    elif path == f"/v1/research-tasks/{TASK}/model-plan":
        route.fulfill(status=404, json={})
    elif path == f"/v1/research-tasks/{TASK}/interaction":
        route.fulfill(
            json={
                "task_id": TASK,
                "run_id": RUN,
                "task_version": 1,
                "available": True,
                "interaction": {
                    "revision": 1,
                    "questions_digest": "b" * 64,
                    "questions": [
                        {
                            "id": "c" * 24,
                            "requirement_line": 1,
                            "requirement": "数据库设计",
                            "prompt": "你做过哪些数据库设计工作？",
                            "reason": "background_not_mentioned",
                            "can_skip": True,
                        }
                    ],
                    "answers": [],
                    "submitted_at": None,
                },
            }
        )
    elif path == f"/v1/research-tasks/{TASK}/report":
        route.fulfill(json=report)
    else:
        unexpected.append((req.method, path))
        route.fulfill(status=503, json={})


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(12000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("http://127.0.0.1:8000/**", api)
        page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        page.route("https://fonts.gstatic.com/**", lambda route: route.abort())

        def open_task():
            page.goto(base + f"/research/{TASK}")
            page.wait_for_load_state("networkidle")

        open_task()
        main = page.locator("main")
        (args.output / "run-dom.txt").write_text(main.inner_text(), encoding="utf-8")
        expect(main.get_by_role("heading", name="正在执行准备任务")).to_be_visible()
        tabs = page.get_by_role("navigation", name="任务内导航")
        expect(tabs.locator('[aria-disabled="true"]')).to_have_count(2)
        expect(tabs.get_by_role("link", name="任务进展")).to_have_class("tab is-active")
        expect(tabs.get_by_role("link", name="准备成果")).to_have_count(0)
        expect(page.locator('.rail a[aria-current="page"]')).to_have_text("准备任务")
        activity = main.get_by_role("list", name="任务活动记录")
        expect(activity.get_by_role("listitem")).to_have_count(2)
        expect(activity).to_contain_text("方案已确认")
        main.get_by_role("button", name="查看更早活动").click()
        expect(activity.get_by_role("listitem")).to_have_count(4)
        expect(activity).to_contain_text("此前执行")
        assert "5" in activity_reads
        expect(main.get_by_role("button", name="查看更早活动")).to_have_count(0)
        page.reload()
        page.wait_for_load_state("networkidle")
        expect(activity.get_by_role("listitem")).to_have_count(2)
        expect(activity).to_contain_text("开始执行")
        mode["activity"] = "error"
        main.get_by_role("button", name="刷新活动").click()
        expect(main.get_by_text("下面保留上次读取的记录。", exact=False)).to_be_visible()
        expect(activity.get_by_role("listitem")).to_have_count(2)
        expect(main.get_by_role("heading", name="正在执行准备任务")).to_be_visible()
        mode["activity"] = "ok"
        main.get_by_role("button", name="刷新活动").click()
        expect(main.get_by_text("下面保留上次读取的记录。", exact=False)).to_have_count(0)
        mode["activity"] = "empty"
        main.get_by_role("button", name="刷新活动").click()
        expect(main.get_by_text("还没有可展示的活动记录。", exact=True)).to_be_visible()
        expect(activity).to_have_count(0)
        mode["activity"] = "ok"
        main.get_by_role("button", name="刷新活动").click()
        expect(activity.get_by_role("listitem")).to_have_count(2)
        checks.append("durable_activity_reload_pagination_prior_run_failure_retry_and_empty")
        checks.append("running_results_disabled_and_correct_active_navigation")
        stages = main.get_by_role("heading", name="执行阶段", exact=True)
        activity_heading = main.get_by_role("heading", name="任务活动", exact=True)
        scope = main.get_by_role("heading", name="本次准备", exact=True)
        assert (
            stages.bounding_box()["y"]
            < activity_heading.bounding_box()["y"]
            < scope.bounding_box()["y"]
        ), "Execution stages and activity must precede the task summary while running"
        checks.append("running_stages_and_activity_precede_task_summary")
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            page.evaluate("window.scrollTo(0, 0)")
            page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                f"run overflow {width}"
            )
            page.screenshot(path=str(args.output / f"S07-{width}.png"), full_page=True)
            if width == 390:
                assert activity.get_by_role("listitem").first.evaluate(
                    "el => getComputedStyle(el).flexDirection === 'row'"
                ), "activity time and title must stay in the same compact row"

        mode["status"] = "waiting_user"
        mode["plan"] = "pending_confirmation"
        open_task()
        expect(main.get_by_role("heading", name="方案等待你确认")).to_be_visible()
        expect(main.get_by_role("link", name="审阅并确认计划", exact=True)).to_be_visible()
        mode["plan"] = "confirmed"
        open_task()
        expect(main.get_by_role("heading", name="等待你补充相关经历")).to_be_visible()
        expect(main.get_by_role("link", name="审阅并确认计划", exact=True)).to_have_count(0)
        expect(main.get_by_text("你做过哪些数据库设计工作？", exact=True)).to_be_visible()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            expect(main.get_by_role("radio", name="暂时跳过")).to_be_visible()
            expect(main.get_by_role("button", name="提交回答，继续执行")).to_be_disabled()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(args.output / f"S08-{width}.png"), full_page=True)
        mode["plan_read"] = False
        mode["status"] = "running"
        open_task()
        expect(main.get_by_text("暂未核对", exact=True)).to_be_visible()
        expect(
            main.get_by_text("尚未核对到方案，不根据任务状态推断已确认。", exact=True)
        ).to_be_visible()
        checks.append("waiting_requires_pending_plan_and_running_never_proves_consent")

        mode["status"] = "partial"
        mode["plan_read"] = True
        open_task()
        expect(tabs.get_by_role("link", name="准备成果")).to_be_visible()
        tabs.get_by_role("link", name="准备成果").click()
        expect(main.get_by_text("资料摘录整理", exact=True)).to_be_visible()
        expect(main.get_by_text("它们不是岗位能力诊断", exact=False)).to_be_visible()
        expect(page.locator('.rail a[aria-current="page"]')).to_have_text("我的成果")
        with page.expect_download() as downloaded:
            main.get_by_role("button", name="导出 Markdown").click()
        path = downloaded.value.path()
        exported = Path(path).read_text(encoding="utf-8")
        assert "# 资料摘录整理" in exported and "不是岗位能力诊断" in exported
        assert report["citations"][0]["quote"] in exported
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                f"report overflow {width}"
            )
            page.screenshot(path=str(args.output / f"S09-{width}.png"), full_page=True)
        main.get_by_role("button", name="查看引用出处（1）").click()
        drawer = page.get_by_role("dialog")
        expect(drawer).to_be_visible()
        expect(drawer.get_by_role("heading", name="相关资料 · 1 条")).to_be_visible()
        expect(drawer).to_contain_text(report["citations"][0]["quote"])
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert drawer.locator(".drawer-body").evaluate(
                "el => el.scrollWidth <= el.clientWidth"
            ), f"citation drawer inner overflow {width}"
            assert drawer.locator(".meta-grid").evaluate(
                """el => {
                  const rows = [...el.children].map(row => row.getBoundingClientRect());
                  return rows.every((row, i) => i === 0 || row.top >= rows[i - 1].bottom - 1);
                }"""
            ), f"citation metadata must stack in rows {width}"
            assert drawer.locator("dd").evaluate_all(
                """els => els.every(el => {
                  const box = el.getBoundingClientRect();
                  return box.width > 0 && box.left >= 0 && box.right <= innerWidth
                    && el.scrollWidth <= el.clientWidth + 1;
                })"""
            ), f"complete citation values must fit {width}"
            expect(drawer.locator("dd").filter(has_text="a" * 40)).to_be_in_viewport()
            expect(drawer.get_by_text("source-version-1", exact=True)).to_be_in_viewport()
            page.screenshot(path=str(args.output / f"S10-drawer-{width}.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 480})
        body = drawer.locator(".drawer-body")
        assert body.evaluate("el => el.scrollHeight > el.clientHeight")
        last_link = drawer.get_by_role("link", name="在 GitHub 中打开")
        last_link.scroll_into_view_if_needed()
        expect(last_link).to_be_in_viewport()
        expect(
            drawer.locator(".drawer-foot").get_by_role("button", name="关闭")
        ).to_be_in_viewport()
        expect(drawer.get_by_role("heading")).to_be_in_viewport()
        page.screenshot(path=str(args.output / "S10-drawer-short-390.png"), full_page=True)
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        checks.append("partial_result_excerpt_disclosure_export_citation_drawer")
        checks.append("citation_metadata_wraps_and_drawer_scrolls_with_fixed_actions")
        assert not errors and not unexpected and not writes, (errors, unexpected, writes)
        (args.output / "result.json").write_text(
            json.dumps(
                {
                    "kind": "fixture_browser_acceptance",
                    "checks": checks,
                    "page_errors": errors,
                    "unhandled_api": unexpected,
                    "writes": writes,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(json.dumps({"passed": len(checks), "checks": checks}, ensure_ascii=False))
    finally:
        browser.close()
