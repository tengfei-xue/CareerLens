"""Real persisted schedule through HTTP and Next; no business API fixtures."""

import json
import sys
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
api, web, task = config["api_origin"], config["web_origin"], config["task_id"]
errors, forbidden, responses, checks = [], [], [], []


def snapshot(page):
    return page.evaluate("async url => (await fetch(url)).json()", api + "/v1/preparation-schedule")


def is_schedule_post(response, operation):
    return (
        response.request.method == "POST"
        and response.url == f"{api}/v1/preparation-schedule/{operation}"
    )


def is_protected(item):
    if item["status"] in {"completed", "skipped"}:
        return True
    if item["scheduled_date"] is None:
        return False
    return item["origin"] == "manual" or item["user_override"] or item["status"] != "suggested"


def notice(page, text):
    status = page.get_by_role("status").filter(has_text=text)
    expect(status).to_be_visible()
    return status


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    applies = []
    page.on(
        "response",
        lambda response: applies.append(response) if is_schedule_post(response, "apply") else None,
    )
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "http://127.0.0.1:8000/**",
        lambda route: (forbidden.append(route.request.url), route.abort()),
    )
    page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
    page.on(
        "response",
        lambda response: (
            responses.append(response.status) if response.url.startswith(api) else None
        ),
    )
    try:
        page.goto(f"{web}/research/{task}/report")
        page.get_by_role("button", name="加入每日练习", exact=True).click()
        expect(page.get_by_role("status")).to_contain_text("已加入 6 项练习")
        first = snapshot(page)
        assert first["revision"] == 1 and len(first["items"]) == 6
        assert all(
            item["status"] == "suggested" and item["source_task_id"] == task
            for item in first["items"]
        )
        page.get_by_role("link", name="去安排练习时间", exact=True).click()
        page.wait_for_url("**/preparation?view=pending")
        expect(page.get_by_role("heading", name="每日安排", exact=True)).to_be_visible()
        expect(page.locator("#schedule-backlog")).to_contain_text("6 项")
        checks.append("saved_report_imports_six_uncompleted_actions")

        page.get_by_role("button", name="设置可投入时间", exact=True).click()
        dialog = page.get_by_role("dialog", name="调整时间与安排", exact=True)
        expect(dialog).to_be_visible()
        today = first["today"]
        end = (date.fromisoformat(today) + timedelta(days=14)).isoformat()
        dialog.get_by_label("准备开始日期", exact=True).fill(today)
        dialog.get_by_label("目标日期", exact=True).fill(end)
        dialog.get_by_label("每天最多投入（分钟）").fill("60")
        dialog.get_by_label("每周最多投入（分钟）").fill("180")
        weekdays = dialog.get_by_role("group", name="通常方便的日子")
        for weekday in weekdays.get_by_role("button").all():
            if weekday.get_attribute("aria-pressed") == "false":
                weekday.click()
        dialog.get_by_role("button", name="预览安排", exact=True).click()
        expect(dialog.get_by_role("heading", name="安排预览", exact=True)).to_be_visible()
        assert snapshot(page)["revision"] == 1
        page.screenshot(path=str(output / "S14-real-preview-1440.png"), full_page=True)
        dialog.get_by_role("button", name="确认保存安排", exact=True).click()
        expect(dialog).not_to_be_visible()
        scheduled = snapshot(page)
        assert scheduled["revision"] == 2
        assert all(
            item["scheduled_date"] and item["status"] == "suggested" for item in scheduled["items"]
        )
        assert scheduled["availability"]["weekly_minutes"] == 180
        checks.append("preview_is_read_only_until_explicit_version_bound_apply")

        page.get_by_role("tab", name="今天", exact=True).click()
        expect(page.get_by_role("tab", name="今天", exact=True)).to_have_attribute(
            "aria-selected", "true"
        )
        rows = page.locator("#schedule-actions div.divide-y > div")
        today_items = [item for item in scheduled["items"] if item["scheduled_date"] == today]
        assert len(today_items) >= 2, today_items
        expect(rows).to_have_count(len(today_items))
        first_line = rows.first.locator("span").first.inner_text()
        rows.first.get_by_role("button", name="完成", exact=True).click()
        finishing = page.get_by_role("dialog", name="记录这次练习完成", exact=True)
        finishing.get_by_label("练习收获或复盘（选填）").fill("独立 HTTP 验证：练习后补充复盘")
        finishing.get_by_role("button", name="确认完成", exact=True).click()
        expect(finishing).not_to_be_visible()
        notice(page, "练习完成已记录。")
        rows.nth(1).locator("summary", has_text="更多").click()
        rows.nth(1).get_by_role("button", name="跳过这项", exact=True).click()
        notice(page, "已跳过。")
        after_feedback = snapshot(page)
        assert after_feedback["revision"] == 4
        assert sum(item["status"] == "completed" for item in after_feedback["items"]) == 1
        assert sum(item["status"] == "skipped" for item in after_feedback["items"]) == 1
        checks.append("completion_and_skip_record_without_automatic_replan")

        page.get_by_role("tab", name="本周", exact=True).click()
        today_date = date.fromisoformat(today)
        week_end = (today_date + timedelta(days=6 - today_date.weekday())).isoformat()
        later_dates = sorted(
            {
                item["scheduled_date"]
                for item in scheduled["items"]
                if item["scheduled_date"] > today
            }
        )
        assert later_dates, scheduled["items"]
        remove_date = later_dates[0]
        if remove_date <= week_end:
            page.locator(f"#schedule-day-{remove_date}").get_by_role("button").first.click()
        else:
            compact = page.locator("#schedule-later div.divide-y > div").first
            compact.locator("summary", has_text="更多").click()
            compact.get_by_role("button", name="调整时间", exact=True).click()
        edit = page.get_by_role("dialog", name="调整练习", exact=True)
        expect(edit).to_be_visible()
        edit.get_by_role("button", name="移除这项练习", exact=True).click()
        removing = page.get_by_role("dialog", name="移除这项行动？", exact=True)
        removing.get_by_role("button", name="移除行动", exact=True).click()
        expect(removing).not_to_be_visible()
        notice(page, "行动已移除，再次导入同一报告不会重新添加。")

        page.get_by_role("button", name="添加练习", exact=True).click()
        adding = page.get_by_role("dialog", name="添加练习", exact=True)
        expect(adding).to_be_visible()
        adding.get_by_label("具体行动", exact=True).fill("自己的项目复盘练习")
        adding.get_by_label("预计投入（分钟）", exact=True).fill("45")
        adding.get_by_role("button", name="保存行动", exact=True).click()
        expect(adding).not_to_be_visible()
        notice(page, "行动已保存。")
        page.reload(wait_until="networkidle")
        saved = snapshot(page)
        assert saved["revision"] == 6 and len(saved["items"]) == 6
        assert sum(item["status"] == "completed" for item in saved["items"]) == 1
        assert sum(item["status"] == "skipped" for item in saved["items"]) == 1
        assert next(item for item in saved["items"] if item["status"] == "completed")[
            "completion_note"
        ]
        assert saved["capacity"] == {"limit": 500, "used": 7, "removed": 1}
        checks.append("completion_skip_removal_and_manual_action_survive_reload")

        active = sorted(
            (
                item
                for item in saved["items"]
                if item["status"] == "suggested" and item["scheduled_date"]
            ),
            key=lambda item: item["scheduled_date"],
        )
        assert active, saved["items"]
        target_date = active[-1]["scheduled_date"]
        if target_date <= week_end:
            trigger = page.locator(f"#schedule-day-{target_date}").get_by_role("button").last
        else:
            compact = page.locator("#schedule-later div.divide-y > div").last
            compact.locator("summary", has_text="更多").click()
            trigger = compact.get_by_role("button", name="调整时间", exact=True)
        trigger.click()
        edit = page.get_by_role("dialog", name="调整练习", exact=True)
        expect(edit).to_be_visible()
        edit.get_by_label("具体行动", exact=True).fill("旧版本不能覆盖这项行动")
        concurrent = page.evaluate(
            """async ({url, body}) => {
          const response = await fetch(url, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
          return {status:response.status, value:await response.json()};
        }""",
            {
                "url": api + "/v1/preparation-schedule/items",
                "body": {
                    "id": str(uuid4()),
                    "expected_revision": 6,
                    "title": "另一窗口添加的练习",
                    "estimated_minutes": 15,
                    "priority": 2,
                    "scheduled_date": today,
                },
            },
        )
        assert concurrent["status"] == 200 and concurrent["value"]["revision"] == 7
        edit.get_by_role("button", name="保存行动", exact=True).click()
        expect(edit.get_by_role("alert")).to_contain_text("计划已发生变化")
        latest = snapshot(page)
        assert latest["revision"] == 7
        assert all(item["title"] != "旧版本不能覆盖这项行动" for item in latest["items"])
        page.keyboard.press("Escape")
        checks.append("real_concurrent_write_returns_409_without_overwriting")

        page.goto(f"{web}/research/{task}/report")
        page.get_by_role("button", name="加入每日练习", exact=True).click()
        notice(page, "保留了你的调整")
        after_repeat = snapshot(page)
        assert after_repeat["revision"] == 7 and len(after_repeat["items"]) == 7
        checks.append("repeat_report_import_preserves_completed_skipped_removed_actions")

        page.goto(web)
        overview = page.get_by_role("region", name="今天的练习", exact=True)
        expect(overview).to_be_visible()
        today_in_latest = [
            item for item in after_repeat["items"] if item["scheduled_date"] == today
        ]
        expect(overview.locator("#overview-schedule-actions ul > li")).to_have_count(
            min(len(today_in_latest), 3)
        )
        expect(overview).to_contain_text(first_line)
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            page.evaluate("scrollTo(0,0)")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S01-real-schedule-{width}.png"), full_page=True)
        checks.append("overview_reads_same_persisted_schedule_and_timezone")

        page.goto(f"{web}/preparation?view=all")
        expect(page.get_by_role("heading", name="每日安排", exact=True)).to_be_visible()
        suggestions = sorted(
            (
                item
                for item in after_repeat["items"]
                if item["status"] == "suggested" and item["scheduled_date"]
            ),
            key=lambda item: item["scheduled_date"],
        )
        max_date = suggestions[-1]["scheduled_date"]
        if max_date <= week_end:
            trigger = page.locator(f"#schedule-day-{max_date}").get_by_role("button").last
        else:
            compact = page.locator("#schedule-later div.divide-y > div").last
            compact.locator("summary", has_text="更多").click()
            trigger = compact.get_by_role("button", name="调整时间", exact=True)
        trigger.click()
        edit = page.get_by_role("dialog", name="调整练习", exact=True)
        expect(edit).to_be_visible()
        edit.get_by_label("优先级", exact=True).select_option("1")
        edit.get_by_role("button", name="保存行动", exact=True).click()
        expect(edit).not_to_be_visible()
        notice(page, "优先级已更新。")
        prioritized_snapshot = snapshot(page)
        assert prioritized_snapshot["revision"] == 8
        candidates = {
            item["id"]
            for item in suggestions
            if item["scheduled_date"] == max_date and not item["user_override"]
        }
        prioritized = [
            item
            for item in prioritized_snapshot["items"]
            if item["id"] in candidates and item["priority"] == 1
        ]
        assert len(prioritized) == 1, prioritized
        later = prioritized[0]
        assert not later["user_override"] and later["scheduled_date"] == max_date

        page.get_by_role("button", name="调整可投入时间", exact=True).click()
        dialog = page.get_by_role("dialog", name="调整时间与安排", exact=True)
        expect(dialog).to_be_visible()
        dialog.get_by_role("button", name="预览安排", exact=True).click()
        expect(dialog.get_by_role("heading", name="安排预览", exact=True)).to_be_visible()
        expect(dialog).to_contain_text("项建议调整")
        before_apply = snapshot(page)
        assert before_apply["revision"] == 8
        page.screenshot(path=str(output / "S14-priority-preview-390.png"), full_page=True)
        dialog.get_by_role("button", name="确认保存安排", exact=True).click()
        expect(dialog).not_to_be_visible()
        final = snapshot(page)
        assert final["revision"] == 9
        reprioritized = next(item for item in final["items"] if item["id"] == later["id"])
        assert reprioritized["scheduled_date"] < max_date
        final_by_id = {item["id"]: item for item in final["items"]}
        protected = [item for item in after_repeat["items"] if is_protected(item)]
        assert all(final_by_id.get(item["id"]) == item for item in protected)
        undated_manual_ids = [
            item["id"]
            for item in after_repeat["items"]
            if item["origin"] == "manual" and item["scheduled_date"] is None
        ]
        assert undated_manual_ids
        assert all(final_by_id[item_id]["scheduled_date"] for item_id in undated_manual_ids)
        protected = [item for item in final["items"] if is_protected(item)]
        checks.append("priority_edit_replans_only_after_explicit_version_bound_preview")

        page.goto(f"{web}/preparation?roleId={config['role_id']}&view=week")
        expect(page.get_by_role("heading", name="每日安排", exact=True)).to_be_visible()
        page.get_by_role("button", name="调整可投入时间", exact=True).click()
        dialog = page.get_by_role("dialog", name="调整时间与安排", exact=True)
        expect(dialog).to_be_visible()
        with page.expect_response(lambda response: is_schedule_post(response, "preview")) as result:
            dialog.get_by_role("button", name="预览安排", exact=True).click()
        focused = result.value.json()
        assert result.value.ok and focused["role_focus"]["role_id"] == config["role_id"]
        assert focused["focused_item_ids"], focused
        expect(dialog.get_by_role("heading", name="安排预览", exact=True)).to_be_visible()
        assert snapshot(page) == final
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S14-role-focus-{width}.png"), full_page=True)
        with page.expect_response(lambda response: is_schedule_post(response, "apply")) as applied:
            dialog.get_by_role("button", name="确认保存安排", exact=True).click()
        assert applied.value.ok
        assert applied.value.request.post_data_json["role_focus"] == focused["role_focus"]
        final = snapshot(page)
        assert final["revision"] == 10
        final_by_id = {item["id"]: item for item in final["items"]}
        assert all(final_by_id.get(item["id"]) == item for item in protected)
        checks.append("role_context_open_version_bound_replan_and_preserve_protected_actions")
        assert not errors and not forbidden and responses.count(409) == 1
        assert all(status in {200, 409} for status in responses), responses
        (output / "schedule-browser-result.json").write_text(
            json.dumps(
                {
                    "real_http_database_web": True,
                    "business_api_fixtures": False,
                    "checks": checks,
                    "api_statuses": responses,
                    "page_errors": errors,
                    "forbidden_user_api": forbidden,
                    "final_revision": final["revision"],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        page.screenshot(path=str(output / "schedule-failure.png"), full_page=True)
        (output / "schedule-failure.html").write_text(page.content(), encoding="utf-8")
        raise
    finally:
        close_browser(browser)
