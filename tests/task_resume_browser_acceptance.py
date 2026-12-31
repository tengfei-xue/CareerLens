"""Fixture-only resume QA. All API traffic is intercepted, including writes."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

TASK = "00000000-0000-4000-8000-000000000001"
web_origin = os.getenv("TASK_RESUME_WEB_ORIGIN", "http://127.0.0.1:3100")
RUN = "00000000-0000-4000-8000-000000000002"
output = Path(os.getenv("TASK_RESUME_OUTPUT", ".local/task-resume-browser"))
output.mkdir(parents=True, exist_ok=True)
state = {"status": "paused", "version": 7, "pause_requested": True, "cancel_requested": False}
mode = {"write": "ok", "plan": True, "status_read": True}
writes, errors, unexpected = [], [], []
source = "https://raw.githubusercontent.com/langchain-ai/langgraph/" + "a" * 40 + "/README.md"
budget = {"max_rounds": 1, "max_results": 3, "timeout_seconds": 600}


def api(route):
    path = route.request.url.split("8000", 1)[1].split("?", 1)[0]
    if path == f"/v1/research-tasks/{TASK}/resume":
        body = route.request.post_data_json
        writes.append(body)
        if mode["write"] == "unknown":
            route.abort("failed")
        elif mode["write"] == "stale":
            state["version"] += 1
            route.fulfill(status=409, json={"error": {"code": "TASK_VERSION_CONFLICT"}})
        else:
            assert body == {"expected_version": state["version"]}
            state.update(status="queued", version=state["version"] + 1, pause_requested=False)
            route.fulfill(status=204, body="")
    elif path == f"/v1/research-tasks/{TASK}":
        if not mode["status_read"]:
            route.fulfill(status=503, json={})
            return
        route.fulfill(
            json={
                "id": TASK,
                "goal": "Python 面试准备",
                "current_run_id": RUN,
                "generation": 1,
                "run_status": state["status"],
                "error_code": None,
                "delivery_recovery": None,
                **state,
            }
        )
    elif path == f"/v1/research-tasks/{TASK}/plan" and mode["plan"]:
        route.fulfill(
            json={
                "task_id": TASK,
                "run_id": RUN,
                "generation": 1,
                "task_status": state["status"],
                "digest": "a" * 64,
                "snapshot": {
                    "schema_version": "profile-plan-v1",
                    "request": {
                        "goal": "Python 面试准备",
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
                        "status": "confirmed",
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
        route.fulfill(
            json={"task_id": TASK, "current_run_id": RUN, "items": [], "next_before": None}
        )
    elif (
        path == f"/v1/research-tasks/{TASK}/model-publish-recovery"
        and route.request.method == "GET"
    ):
        route.fulfill(
            json={
                "task_id": TASK,
                "run_id": RUN,
                "resume_no": 0,
                "eligible": False,
                "reason": "unsupported",
            }
        )
    elif path in (f"/v1/research-tasks/{TASK}/plan", f"/v1/research-tasks/{TASK}/model-plan"):
        route.fulfill(status=404, json={})
    else:
        unexpected.append(path)
        route.fulfill(status=503, json={})


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("http://127.0.0.1:8000/**", api)
    page.goto(f"{web_origin}/research/{TASK}")
    controls = page.get_by_role("region", name="任务操作")
    resume = controls.get_by_role("button", name="继续执行", exact=True)
    expect(resume).to_be_enabled()
    resume.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("从已保存的进度继续")
    page.keyboard.press("Escape")
    assert not writes
    resume.click()
    page.screenshot(path=str(output / "S07-resume-confirm-1440.png"), full_page=True)
    dialog.get_by_role("button", name="确认继续执行", exact=True).dblclick()
    expect(page.get_by_role("heading", level=1)).not_to_contain_text("已暂停")
    expect(resume).to_have_count(0)
    assert writes == [{"expected_version": 7}]
    state.update(status="paused", version=9, pause_requested=True)
    mode["write"] = "unknown"
    page.reload()
    resume.click()
    dialog.get_by_role("button", name="确认继续执行", exact=True).click()
    expect(controls).to_contain_text("操作结果暂未确认")
    expect(resume).to_be_disabled()
    controls.get_by_role("button", name="读取最新状态", exact=True).click()
    expect(resume).to_be_disabled()
    assert len(writes) == 2
    page.set_viewport_size({"width": 390, "height": 850})
    page.screenshot(path=str(output / "S07-resume-unknown-390.png"), full_page=True)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    state["version"] = 10
    mode["write"] = "stale"
    page.reload()
    resume.click()
    dialog.get_by_role("button", name="确认继续执行", exact=True).click()
    expect(resume).to_be_enabled()
    assert len(writes) == 3
    mode["plan"] = False
    page.reload()
    expect(controls.get_by_role("button", name="取消任务", exact=True)).to_be_enabled()
    expect(resume).to_have_count(0)
    mode.update(plan=True, write="unknown")
    page.goto(f"{web_origin}/research/{TASK}/recovery")
    expect(page.get_by_role("heading", level=1)).to_have_text("任务已暂停")
    resume.click()
    dialog.get_by_role("button", name="确认继续执行", exact=True).click()
    expect(controls).to_contain_text("操作结果暂未确认")
    expect(resume).to_be_disabled()
    controls.get_by_role("button", name="读取最新状态", exact=True).click()
    expect(resume).to_be_disabled()
    assert len(writes) == 4
    activity = page.locator(".task-activity-tools")
    summary = activity.locator("p").bounding_box()
    actions = activity.locator(".task-activity-actions").bounding_box()
    assert summary and actions and summary["y"] + summary["height"] <= actions["y"], (
        "Mobile activity filters must sit below the explanation",
        summary,
        actions,
    )
    page.screenshot(path=str(output / "S12-paused-390.png"), full_page=True)
    mode["status_read"] = False
    page.get_by_role("button", name="重新读取状态", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_have_text("暂时无法核对任务状态")
    expect(controls.get_by_role("button", name="取消任务", exact=True)).to_be_disabled()
    expect(page.get_by_text("Python 面试准备", exact=True)).to_be_visible()
    mode.update(status_read=True, write="ok")
    state.update(version=20)
    page.get_by_role("button", name="重新读取状态", exact=True).click()
    expect(resume).to_be_enabled()
    resume.click()
    dialog.get_by_role("button", name="确认继续执行", exact=True).click()
    expect(page.get_by_role("heading", level=1)).to_have_text("已排队，等待开始")
    assert len(writes) == 5
    state.update(status="reconciling", version=22)
    page.reload()
    expect(page.get_by_role("heading", level=1)).to_have_text("结果待核对")
    expect(page.get_by_role("link", name="设置另一项准备", exact=True)).to_have_count(0)
    expect(resume).to_have_count(0)
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.screenshot(path=str(output / "S12-unknown-1440.png"), full_page=True)
    state.update(status="failed", version=23)
    page.reload()
    expect(page.get_by_role("heading", level=1)).to_have_text("准备任务未完成")
    expect(page.get_by_role("link", name="设置另一项准备", exact=True)).to_have_attribute(
        "href", "/research/new"
    )
    expect(page.get_by_role("link", name="查看准备成果", exact=True)).to_have_count(0)
    for width, height in ((390, 850), (1440, 1000)):
        page.set_viewport_size({"width": width, "height": height})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(output / f"S12-failed-{width}.png"), full_page=True)
    state.update(status="partial", version=24)
    page.reload()
    expect(page.get_by_role("link", name="查看准备成果", exact=True)).to_have_attribute(
        "href", f"/research/{TASK}/report"
    )
    assert len(writes) == 5
    assert not errors and not unexpected, (errors, unexpected)
    (output / "result.json").write_text(
        json.dumps(
            {
                "kind": "fixture_browser",
                "checks": [
                    "resume_escape_no_write",
                    "single_resume_and_readback",
                    "unknown_locked",
                    "stale_readback",
                    "unknown_plan_no_resume",
                    "mobile_no_overflow",
                    "recovery_same_version_unknown_locked",
                    "failed_refresh_preserves_record_and_blocks_controls",
                    "recovery_resume_readback",
                    "unknown_no_new_task",
                    "failed_no_report_and_partial_report_link",
                ],
                "writes": writes,
                "errors": errors,
                "unexpected": unexpected,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    browser.close()
print("PASS: eleven fixture-only resume/recovery checks")
