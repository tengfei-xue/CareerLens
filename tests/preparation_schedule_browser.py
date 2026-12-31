"""S14 fixture-only interaction and visual checks. All API traffic is intercepted."""

import copy
import json
import os
from pathlib import Path
from uuid import UUID

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path(os.getenv("SCHEDULE_BROWSER_OUTPUT", str(ROOT / ".local/schedule-browser")))
OUTPUT.mkdir(parents=True, exist_ok=True)
ORIGIN = os.getenv("SCHEDULE_WEB_ORIGIN", "http://127.0.0.1:3100")
TODAY = "2026-11-17"


def item(number, title, day, status="suggested"):
    return dict(
        id=str(UUID(int=number)),
        title=title,
        instructions="梳理方案取舍，练习说明验证过程与失败场景。",
        estimated_minutes=30,
        priority=2,
        origin="report",
        status=status,
        scheduled_date=day,
        user_override=False,
        completion_note="",
        completed_at=None,
        source_task_id=str(UUID(int=100)),
        source_report_id=str(UUID(int=101)),
    )


initial = dict(
    revision=1,
    availability=dict(
        timezone="Asia/Shanghai",
        start_date="2026-11-16",
        target_date="2026-12-13",
        daily_minutes=60,
        weekly_minutes=300,
        preferred_weekdays=[1, 2, 3, 4, 5],
    ),
    today=TODAY,
    timezone="Asia/Shanghai",
    updated_at="2026-11-17T00:00:00Z",
    items=[
        item(1, "项目讲述 · 整理 Agent 工作流的设计与取舍", TODAY),
        item(2, "学习实践 · 验证数据库索引与查询计划", "2026-11-18", "accepted"),
        item(3, "面试练习 · 解释任务中断与恢复策略", None),
    ],
)
state, errors, unexpected, checks = copy.deepcopy(initial), [], [], []
mode = {"value": "normal"}
held = []
api_calls = []
pending_preview = None


def api(route):
    global pending_preview
    path = route.request.url.split("8000", 1)[1]
    api_calls.append((route.request.method, path))
    if route.request.method == "GET" and path == "/v1/research-tasks/overview":
        route.fulfill(json={"current": None, "waiting": [], "results": []})
        return
    if route.request.method == "GET" and path == "/v1/task-reminders":
        route.fulfill(json={"items": []})
        return
    if route.request.method == "GET" and path == "/v1/learning-resources/automatic":
        route.fulfill(json={"status": "disabled", "result": None, "new_count": 0})
        return
    if not path.startswith("/v1/preparation-schedule"):
        unexpected.append(path)
        route.fulfill(status=404, json={})
        return
    if mode["value"] == "unavailable":
        route.fulfill(status=503, json={})
        return
    body = route.request.post_data_json or {}
    if mode["value"] == "hold_complete" and body.get("action") == "complete":
        held.append(route)
        return
    if mode["value"] == "conflict" and route.request.method != "GET":
        route.fulfill(status=409, json={})
        return
    if route.request.method == "GET":
        route.fulfill(json=state)
        return
    assert body["expected_revision"] == state["revision"]
    if path.endswith("/preview"):
        row = next(v for v in state["items"] if v["id"] == str(UUID(int=3)))
        proposed_date = (
            "2026-11-19"
            if not any(v["status"] == "skipped" for v in state["items"])
            else "2026-11-18"
        )
        if mode["value"] == "no_changes":
            proposed_date = row["scheduled_date"]
        preview_items = [
            {**v, "scheduled_date": proposed_date} if v["id"] == row["id"] else v
            for v in state["items"]
        ]
        changes = (
            []
            if row["scheduled_date"] == proposed_date
            else [
                dict(
                    item_id=row["id"],
                    previous_date=row["scheduled_date"],
                    proposed_date=proposed_date,
                )
            ]
        )
        pending_preview = dict(availability=body["availability"], items=preview_items)
        route.fulfill(
            json=dict(
                revision=state["revision"],
                availability=body["availability"],
                today=TODAY,
                items=preview_items,
                changes=changes,
                unscheduled=[],
                conflicts=[],
                preview_digest="a" * 64,
            )
        )
        return
    if path.endswith("/apply"):
        assert pending_preview is not None
        state["availability"] = pending_preview["availability"]
        state["items"] = pending_preview["items"]
        pending_preview = None
    elif path.endswith("/items"):
        state["items"].append(
            dict(
                **{k: v for k, v in body.items() if k != "expected_revision"},
                origin="manual",
                status="accepted",
                instructions="",
                user_override=True,
                completion_note="",
                completed_at=None,
                source_task_id=None,
                source_report_id=None,
            )
        )
    elif "/items/" in path:
        row = next(v for v in state["items"] if v["id"] == path.rsplit("/", 1)[1])
        if body["action"] == "complete":
            row.update(
                status="completed",
                completion_note=body["completion_note"],
                completed_at="2026-11-17T02:00:00Z",
            )
        elif body["action"] == "skip":
            row.update(status="skipped")
        elif body["action"] == "remove":
            state["items"].remove(row)
        else:
            raise AssertionError("unexpected fixture action")
    else:
        unexpected.append(path)
        route.fulfill(status=404, json={})
        return
    state["revision"] += 1
    route.fulfill(json=state)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("http://127.0.0.1:8000/**", api)
    page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
    try:
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            page.goto(ORIGIN + "/preparation", wait_until="networkidle")
            expect(page.get_by_role("heading", name="准备计划", exact=True)).to_be_visible()
            expect(page.locator(".schedule-row")).to_have_count(2)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(OUTPUT / f"S14-{width}.png"), full_page=True)
        checks.append("correct_week_and_no_overflow_at_1440_768_390")
        page.get_by_role("tab", name="今天", exact=True).click()
        expect(page.locator(".schedule-row")).to_have_count(1)
        page.keyboard.press("ArrowRight")
        expect(page.get_by_role("tab", name="本周", exact=True)).to_be_focused()
        expect(page.locator(".schedule-row")).to_have_count(2)
        checks.append("today_week_and_keyboard_tabs")
        page.get_by_role("tab", name="今天", exact=True).click()
        assert "view=today" in page.url
        page.go_back()
        expect(page.get_by_role("tab", name="本周", exact=True)).to_have_attribute(
            "aria-selected", "true"
        )
        page.reload(wait_until="networkidle")
        expect(page.get_by_role("tab", name="本周", exact=True)).to_have_attribute(
            "aria-selected", "true"
        )
        checks.append("view_url_reload_and_browser_history_stay_in_sync")
        state["items"].extend(
            [
                item(11, "本周周日复盘", "2026-11-22", "accepted"),
                item(12, "下周一练习系统设计", "2026-11-23"),
                item(13, "下周二模拟面试", "2026-11-24", "accepted"),
                item(14, "下周已跳过的练习", "2026-11-25", "skipped"),
            ]
        )
        page.goto(ORIGIN + "/preparation?view=future", wait_until="networkidle")
        future_tab = page.get_by_role("tab", name="后续安排", exact=True)
        expect(future_tab).to_have_attribute("aria-selected", "true")
        panel = page.get_by_role("tabpanel")
        expect(panel.get_by_role("heading").filter(has_text="下周一练习系统设计")).to_be_visible()
        expect(panel.get_by_role("heading").filter(has_text="下周二模拟面试")).to_be_visible()
        expect(panel.locator(".schedule-row")).to_have_count(2)
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(OUTPUT / f"S14-future-{width}.png"), full_page=True)
        future_tab.press("ArrowLeft")
        expect(page.get_by_role("tab", name="本周", exact=True)).to_be_focused()
        expect(panel.get_by_role("heading", name="本周周日复盘")).to_be_visible()
        expect(panel.get_by_role("heading", name="下周一练习系统设计")).to_have_count(0)
        page.go_back()
        expect(future_tab).to_have_attribute("aria-selected", "true")
        del state["items"][-4:]
        page.reload(wait_until="networkidle")
        expect(panel.get_by_role("heading", name="本周之后还没有安排")).to_be_visible()
        page.get_by_role("tab", name="本周", exact=True).click()
        checks.append("future_view_week_boundary_history_empty_and_responsive")
        page.locator(".schedule-row").first.get_by_role("button", name="完成", exact=True).click()
        dialog = page.get_by_role("dialog", name="记录这次练习完成")
        dialog.get_by_label("练习收获或复盘（选填）").fill("补充了失败恢复的验证步骤")
        mode["value"] = "hold_complete"
        dialog.get_by_role("button", name="确认完成", exact=True).click()
        expect(dialog.get_by_role("button", name="处理中…")).to_be_disabled()
        page.keyboard.press("Escape")
        expect(dialog).to_be_visible()
        assert len(held) == 1
        held.pop().fulfill(status=503, json={})
        expect(dialog.get_by_role("alert")).to_contain_text("暂时无法保存")
        mode["value"] = "normal"
        checks.append("busy_confirmation_keeps_context_on_escape_and_failure")
        dialog.get_by_role("button", name="确认完成", exact=True).click()
        expect(dialog).not_to_be_visible()
        expect(page.locator(".schedule-row").first).to_contain_text("补充了失败恢复的验证步骤")
        expect(page.get_by_role("heading", name="安排预览")).to_be_visible()
        page.get_by_role("button", name="确认保存安排", exact=True).click()
        expect(page.get_by_role("heading", name="安排预览")).not_to_be_visible()
        checks.append("explicit_completion_and_optional_reflection")
        page.get_by_role("button", name="添加行动", exact=True).click()
        dialog = page.get_by_role("dialog", name="添加准备行动")
        dialog.get_by_label("具体行动", exact=True).fill("整理自己的项目复盘")
        dialog.get_by_label("日期（可留空）", exact=True).fill(TODAY)
        dialog.get_by_role("button", name="保存行动", exact=True).click()
        expect(dialog).not_to_be_visible()
        expect(page.locator(".schedule-row")).to_have_count(4)
        page.reload(wait_until="networkidle")
        expect(page.locator(".schedule-row")).to_have_count(4)
        checks.append("add_action_and_refetch_preserves_saved_fixture")
        page.get_by_role("button", name="调整时间与安排", exact=True).click()
        dialog = page.get_by_role("dialog", name="调整时间与安排")
        dialog.get_by_label("每天最多投入（分钟）").fill("45")
        dialog.get_by_role("button", name="预览安排", exact=True).click()
        expect(dialog.get_by_role("heading", name="安排预览")).to_be_visible()
        assert state["availability"]["daily_minutes"] == 60
        page.screenshot(path=str(OUTPUT / "S14-preview-390.png"), full_page=True)
        mode["value"] = "conflict"
        dialog.get_by_role("button", name="确认保存安排", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("计划已发生变化")
        expect(page.get_by_text("重新读取岗位与计划", exact=True)).to_have_count(0)
        expect(dialog.get_by_role("heading", name="安排预览")).not_to_be_visible()
        expect(dialog.get_by_role("button", name="确认保存安排", exact=True)).to_have_count(0)
        expect(dialog.get_by_label("每天最多投入（分钟）")).to_have_value("45")
        mode["value"] = "normal"
        dialog.get_by_role("button", name="读取最新计划", exact=True).click()
        expect(dialog.get_by_role("alert")).to_have_count(0)
        dialog.get_by_role("button", name="预览安排", exact=True).click()
        expect(dialog.get_by_role("heading", name="安排预览")).to_be_visible()
        checks.append("stale_preview_is_cleared_and_inputs_survive_reload")
        dialog.get_by_role("button", name="确认保存安排", exact=True).click()
        expect(dialog).not_to_be_visible()
        assert state["availability"]["daily_minutes"] == 45
        checks.append("preview_is_not_save_until_explicit_acceptance")
        mode["value"] = "no_changes"
        requests_before = len(api_calls)
        row = page.locator(".schedule-row").filter(has_text=initial["items"][1]["title"])
        row.get_by_role("button", name="完成", exact=True).click()
        page.get_by_role("dialog", name="记录这次练习完成").get_by_role(
            "button", name="确认完成", exact=True
        ).click()
        expect(page.get_by_role("status").filter(has_text="剩余安排无需调整")).to_be_visible()
        expect(page.get_by_role("dialog", name="调整时间与安排")).to_have_count(0)
        assert state["items"][1]["status"] == "completed"
        assert [
            (method, path) for method, path in api_calls[requests_before:] if method != "GET"
        ] == [
            ("PATCH", f"/v1/preparation-schedule/items/{initial['items'][1]['id']}"),
            ("POST", "/v1/preparation-schedule/preview"),
        ]
        mode["value"] = "normal"
        checks.append("unchanged_feedback_preview_does_not_prompt_or_apply")
        page.get_by_role("tab", name="全部", exact=True).click()
        mode["value"] = "conflict"
        page.locator(".schedule-row").first.get_by_role("button", name="调整", exact=True).click()
        dialog = page.get_by_role("dialog", name="调整行动")
        dialog.get_by_label("具体行动", exact=True).fill("不应写入的旧版本编辑")
        dialog.get_by_role("button", name="保存行动", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("计划已发生变化")
        assert all(v["title"] != "不应写入的旧版本编辑" for v in state["items"])
        page.keyboard.press("Escape")
        checks.append("conflict_keeps_editor_and_does_not_fake_success")
        mode["value"] = "unavailable"
        page.reload(wait_until="networkidle")
        expect(page.locator("main").get_by_role("alert")).to_contain_text("计划暂未更新")
        checks.append("unavailable_does_not_substitute_local_plan")
        mode["value"] = "normal"
        state.clear()
        state.update(copy.deepcopy(initial))
        api_calls.clear()
        pending_preview = None
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.goto(ORIGIN, wait_until="networkidle")
        overview = page.locator(".overview-schedule")
        expect(overview.get_by_role("link", name=initial["items"][0]["title"])).to_be_visible()
        expect(page.get_by_label("账户菜单").get_by_text("本机验收", exact=True)).to_be_visible()
        schedule_card = page.locator(".overview-workspace-grid > .panel")
        pending_card = page.get_by_role("heading", name="待你确认", exact=True)
        results_card = page.get_by_role("heading", name="已生成成果", exact=True)
        schedule_box = schedule_card.bounding_box()
        pending_box = pending_card.bounding_box()
        results_box = results_card.bounding_box()
        assert schedule_box and pending_box and results_box
        assert pending_box["x"] >= schedule_box["x"] + schedule_box["width"]
        assert pending_box["x"] == results_box["x"] and pending_box["y"] < results_box["y"]
        checks.append("overview_groups_pending_and_results_in_the_right_column")
        expect(overview.locator(".overview-schedule-list li")).to_have_count(1)
        action_title = initial["items"][0]["title"]
        overview.get_by_role("button", name=f"记录完成：{action_title}").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="确认完成").click()
        expect(dialog.get_by_role("heading", name="剩余准备安排建议")).to_be_visible()
        expect(dialog).to_contain_text("11-19")
        assert not any(path.endswith("/apply") for _, path in api_calls)
        dialog.get_by_role("button", name="确认更新安排").click()
        expect(dialog).not_to_be_visible()
        expect(overview.locator(".overview-schedule-list li").first).to_contain_text("已完成")
        assert state["items"][2]["scheduled_date"] == "2026-11-19"
        checks.append("overview_completion_refreshes_and_requires_replan_confirmation")
        overview.get_by_role("tab", name="本周", exact=True).click()
        expect(overview.locator(".overview-schedule-list li")).to_have_count(3)
        page.screenshot(path=str(OUTPUT / "S01-schedule-1440.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 1000})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        schedule_box = schedule_card.bounding_box()
        pending_box = pending_card.bounding_box()
        assert schedule_box and pending_box
        assert pending_box["y"] >= schedule_box["y"] + schedule_box["height"]
        page.screenshot(path=str(OUTPUT / "S01-schedule-390.png"), full_page=True)
        state["today"] = "2026-11-18"
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(overview).to_contain_text("2026-11-18")
        overview.get_by_role("tab", name="今天", exact=True).click()
        expect(overview.locator(".overview-schedule-list li")).to_have_count(1)
        expect(overview.get_by_role("link", name=initial["items"][1]["title"])).to_be_visible()
        overview.get_by_role("button", name=f"跳过：{initial['items'][1]['title']}").click()
        expect(
            overview.get_by_role("dialog").get_by_role("heading", name="剩余准备安排建议")
        ).to_be_visible()
        expect(overview.get_by_role("dialog")).to_contain_text("11-18")
        expect(
            overview.locator(".overview-schedule-list li").filter(has_text="已跳过")
        ).to_have_count(1)
        overview.get_by_role("dialog").get_by_role("button", name="先保留当前安排").click()
        expect(overview.get_by_role("dialog")).not_to_be_visible()
        expect(
            overview.locator(".overview-schedule-list li").filter(has_text="已跳过")
        ).to_have_count(1)
        assert state["items"][1]["status"] == "skipped"
        assert state["items"][2]["scheduled_date"] == "2026-11-19"
        checks.append("overview_skip_saves_feedback_without_applying_unconfirmed_preview")
        state.clear()
        state.update(copy.deepcopy(initial))
        pending_preview = None
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(overview.locator(".overview-schedule-list li")).to_have_count(1)
        overview.get_by_role("link", name="1 项待安排", exact=True).click()
        expect(page.get_by_role("tab", name="待安排 1", exact=True)).to_have_attribute(
            "aria-selected", "true"
        )
        expect(page.locator(".schedule-row")).to_have_count(1)
        state["today"] = "2026-11-19"
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.get_by_role("tab", name="待安排 3", exact=True)).to_have_attribute(
            "aria-selected", "true"
        )
        expect(page.locator(".schedule-row")).to_have_count(3)
        checks.append("overview_projects_same_plan_and_rollover_preserves_overdue_actions")
        mode["value"] = "unavailable"
        page.goto(ORIGIN, wait_until="networkidle")
        expect(page.locator(".overview-schedule").get_by_role("alert")).to_contain_text(
            "准备安排暂时无法更新"
        )
        expect(page.locator(".overview-schedule-list")).to_have_count(0)
        checks.append("overview_unavailable_is_not_an_empty_or_fabricated_plan")
        assert not errors and not unexpected, (errors, unexpected)
        result = dict(
            kind="fixture_only_not_full_stack",
            checks=checks,
            page_errors=errors,
            unexpected_api=unexpected,
        )
        (OUTPUT / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(result, ensure_ascii=False))
    except Exception:
        page.screenshot(path=str(OUTPUT / "failure.png"), full_page=True)
        (OUTPUT / "failure.html").write_text(page.content(), encoding="utf-8")
        (OUTPUT / "failure.json").write_text(
            json.dumps(
                dict(checks=checks, errors=errors, unexpected=unexpected), ensure_ascii=False
            ),
            encoding="utf-8",
        )
        raise
    finally:
        browser.close()
