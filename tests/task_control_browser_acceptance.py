"""Fixture-only S07 control QA; blocks all API traffic from user services."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

TASK = "00000000-0000-4000-8000-000000000001"
RUN = "00000000-0000-4000-8000-000000000002"
origin = os.getenv("TASK_CONTROL_WEB_ORIGIN", "http://127.0.0.1:3100")
output = Path(os.getenv("TASK_CONTROL_OUTPUT", ".local/task-control-browser"))
output.mkdir(exist_ok=True)
state = {"version": 3, "status": "running", "pause_requested": False, "cancel_requested": False}
writes, errors, unexpected = [], [], []
mode = ["ok"]


def route_api(route):
    path = route.request.url.split("8000", 1)[1].split("?", 1)[0]
    if path == f"/v1/research-tasks/{TASK}/control":
        body = route.request.post_data_json
        writes.append(body)
        if mode[0] == "unknown":
            route.abort("failed")
        elif mode[0] == "stale":
            state["version"] += 1
            route.fulfill(status=409, json={"error": {"code": "TASK_VERSION_CONFLICT"}})
        else:
            assert body["expected_version"] == state["version"]
            state[body["action"] + "_requested"] = True
            state["version"] += 1
            route.fulfill(status=204, body="")
    elif path == f"/v1/research-tasks/{TASK}":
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
    elif path == f"/v1/research-tasks/{TASK}/activity":
        route.fulfill(
            json={"task_id": TASK, "current_run_id": RUN, "items": [], "next_before": None}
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
    page.route("http://127.0.0.1:8000/**", route_api)
    page.goto(f"{origin}/research/{TASK}")
    controls = page.get_by_role("region", name="任务操作")
    expect(controls.get_by_role("button", name="暂停任务", exact=True)).to_be_enabled()
    controls.get_by_role("button", name="取消任务", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    assert dialog.evaluate("el => el.getBoundingClientRect().width <= 520")
    assert dialog.evaluate("el => getComputedStyle(el).borderTopWidth === '1px'")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    assert not writes
    controls.get_by_role("button", name="暂停任务", exact=True).click()
    page.screenshot(path=str(output / "S07-control-dialog-1440.png"), full_page=True)
    page.set_viewport_size({"width": 390, "height": 850})
    assert dialog.evaluate("el => el.getBoundingClientRect().width <= innerWidth - 32")
    page.screenshot(path=str(output / "S07-control-dialog-390.png"), full_page=True)
    page.set_viewport_size({"width": 1440, "height": 1000})
    dialog.get_by_role("button", name="确认暂停", exact=True).dblclick()
    expect(controls).to_contain_text("等待执行进程在安全位置暂停")
    assert writes == [{"action": "pause", "expected_version": 3}]
    expect(controls.get_by_role("button", name="暂停任务", exact=True)).to_be_disabled()
    expect(page.locator("h1")).not_to_contain_text("已暂停")
    state.update(version=5, status="running", pause_requested=False)
    mode[0] = "unknown"
    page.reload()
    controls.get_by_role("button", name="取消任务", exact=True).click()
    dialog.get_by_role("button", name="确认取消任务", exact=True).click()
    expect(controls).to_contain_text("操作结果暂未确认")
    expect(controls.get_by_role("button", name="取消任务", exact=True)).to_be_disabled()
    controls.get_by_role("button", name="读取最新状态", exact=True).click()
    expect(controls.get_by_role("button", name="取消任务", exact=True)).to_be_disabled()
    assert len(writes) == 2
    page.set_viewport_size({"width": 390, "height": 850})
    page.screenshot(path=str(output / "S07-control-unknown-390.png"), full_page=True)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    state.update(version=6, status="running")
    mode[0] = "stale"
    page.reload()
    controls.get_by_role("button", name="取消任务", exact=True).click()
    dialog.get_by_role("button", name="确认取消任务", exact=True).click()
    expect(controls.get_by_role("button", name="取消任务", exact=True)).to_be_enabled()
    assert len(writes) == 3
    assert not errors and not unexpected, (errors, unexpected)
    (output / "result.json").write_text(
        json.dumps(
            {
                "kind": "fixture_browser",
                "checks": [
                    "dialog_escape_no_write",
                    "single_submit_request_not_completion",
                    "unknown_same_version_locked",
                    "stale_version_readback",
                    "mobile_no_overflow",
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
print("PASS: five fixture-only task control browser checks")
