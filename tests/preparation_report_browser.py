"""Fixture-only S09 browser acceptance; blocks all real API traffic."""

import copy
import json
import os
from pathlib import Path
from uuid import UUID

from playwright.sync_api import expect, sync_playwright

TASK = "00000000-0000-4000-8000-000000000001"
ROLE = "00000000-0000-4000-8000-000000000002"
output = Path(os.getenv("SCHEDULE_BROWSER_OUTPUT", ".local/preparation-report-browser"))
output.mkdir(parents=True, exist_ok=True)
errors, unexpected, checks = [], [], []
quote = "LangGraph durable execution checkpoint recovery"
items = [
    {
        "requirement_line": 1,
        "requirement": "LangGraph durable execution",
        "background_status": "related_background",
        "related_background": [{"id": "p1", "title": "Agent 任务平台项目"}],
        "actions": [
            "整理项目中自己的职责、技术选择和结果，准备具体例子。",
            "通过最小实践验证任务中断后的恢复行为。",
        ],
        "citation_ids": [TASK],
        "material_status": "keyword_related",
    },
    {
        "requirement_line": 2,
        "requirement": "PostgreSQL query optimization",
        "background_status": "not_mentioned",
        "related_background": [],
        "actions": [
            "个人背景尚未提到此项，先补充已有经历，再安排学习实践。",
            "练习解释查询计划与索引取舍，记录仍需核对的问题。",
        ],
        "citation_ids": [],
        "material_status": "not_found",
    },
]
payload = {
    "role_id": ROLE,
    "body_json": {
        "schema_version": "research-report-v1",
        "adapter": "deterministic-copy-v1",
        "goal": "围绕应用工程师整理本次面试准备内容",
        "unknowns": [],
        "claims": [
            {
                "id": TASK,
                "type": "fact",
                "review_status": "verified",
                "text": quote,
                "citation_ids": [TASK],
            }
        ],
        "preparation": {
            "schema_version": "interview-preparation-report-v1",
            "method": "local-requirement-outline-v1",
            "draft_id": TASK,
            "draft_digest": "a" * 64,
            "sections": [
                {"kind": kind, "items": copy.deepcopy(items)}
                for kind in ("gap_report", "skill_recommendations", "interview_checklist")
            ],
            "limitations": [
                "按保存的岗位与背景生成准备提纲，未进行能力测评。",
                "资料仅按关键词关联，未提到不代表不会。",
            ],
        },
    },
    "citations": [
        {
            "claim_id": TASK,
            "ordinal": 0,
            "source_id": TASK,
            "source_version_id": TASK,
            "chunk_id": TASK,
            "quote": quote,
            "locator_json": {
                "source": {
                    "repository_uri": "https://github.com/langchain-ai/langgraph",
                    "path": "README.md",
                    "commit_sha": "a" * 40,
                },
                "line_start": 1,
                "line_end": 2,
            },
        }
    ],
}
mode = {"value": "normal"}
origin = os.getenv("SCHEDULE_WEB_ORIGIN", "http://127.0.0.1:3100")
schedule = dict(
    revision=0,
    availability=None,
    items=[],
    today="2026-11-17",
    timezone="Asia/Shanghai",
    updated_at=None,
)
imports = []


def api(route):
    path = route.request.url.split("8000", 1)[1]
    if path.startswith("/v1/preparation-schedule"):
        if route.request.method == "GET":
            route.fulfill(json=schedule)
        else:
            request = route.request.post_data_json
            assert path.endswith("/import-report") and request["task_id"] == TASK
            assert request["expected_revision"] == schedule["revision"]
            imports.append(request)
            if mode["value"] == "import_conflict":
                route.fulfill(status=409, json={})
                return
            count = 0 if schedule["items"] else 6
            if count:
                schedule["revision"] = 1
                schedule["updated_at"] = "2026-11-17T00:00:00Z"
                schedule["items"] = [
                    dict(
                        id=str(UUID(int=i + 100)),
                        title="整理岗位要求与项目经历",
                        instructions="练习并复盘",
                        estimated_minutes=30,
                        priority=2,
                        origin="report",
                        status="suggested",
                        scheduled_date=None,
                        user_override=False,
                        completion_note="",
                        completed_at=None,
                        source_task_id=TASK,
                        source_report_id=TASK,
                    )
                    for i in range(count)
                ]
            route.fulfill(json={**schedule, "imported_count": count})
        return
    if route.request.url.split("8000", 1)[1] != f"/v1/research-tasks/{TASK}/report":
        unexpected.append(route.request.url)
        route.fulfill(status=503, json={})
        return
    data = copy.deepcopy(payload)
    if mode["value"] == "legacy":
        del data["body_json"]["preparation"]
    elif mode["value"] == "no_material":
        data["body_json"]["claims"] = []
        data["citations"] = []
        data["body_json"]["unknowns"] = ["本次没有找到可核验原文。"]
        for section in data["body_json"]["preparation"]["sections"]:
            for item in section["items"]:
                item.update(citation_ids=[], material_status="not_found")
    elif mode["value"] == "invalid":
        data["body_json"]["preparation"]["sections"][0]["items"][0]["citation_ids"] = ["unknown"]
    elif mode["value"] == "missing_locator":
        data["citations"][0]["locator_json"] = {}
    route.fulfill(json=data)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    context = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("http://127.0.0.1:8000/**", api)
    page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
    try:
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            page.goto(f"{origin}/research/{TASK}/report")
            expect(page.get_by_role("heading", name="岗位要求与个人背景对照")).to_be_visible()
            expect(page.get_by_role("link", name="查看岗位学习资料")).to_have_attribute(
                "href", f"/sources?roleId={ROLE}"
            )
            assert page.locator(".preparation-result").count() == 3
            assert page.locator(".preparation-item").count() == 6
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S09-{width}.png"), full_page=True)
        checks.append("three_outputs_and_no_horizontal_overflow_at_1440_768_390")
        page.get_by_role("navigation", name="成果内容").get_by_role(
            "link", name="面试准备清单"
        ).click()
        assert page.url.endswith("#preparation-interview_checklist")
        checks.append("section_navigation")
        trigger = page.locator("#preparation-interview_checklist").get_by_role(
            "button", name="查看摘录 1"
        )
        trigger.click()
        drawer = page.get_by_role("dialog", name="相关资料 · 1 条")
        expect(drawer).to_be_visible()
        expect(drawer).to_contain_text(quote)
        expect(drawer.get_by_role("link", name="在 GitHub 中打开")).to_have_attribute(
            "href", f"https://github.com/langchain-ai/langgraph/blob/{'a' * 40}/README.md#L1-L2"
        )
        for width in (390, 1440):
            page.set_viewport_size({"width": width, "height": 1000})
            assert drawer.evaluate("el => el.scrollWidth <= el.clientWidth")
            page.screenshot(path=str(output / f"S10-versioned-{width}.png"))
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).not_to_be_visible()
        expect(trigger).to_be_focused()
        checks.append("bound_evidence_drawer_and_focus_return")
        downloads = []
        page.on("download", lambda download: downloads.append(download))
        export_trigger = page.get_by_role("button", name="导出 Markdown", exact=True)
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            count_before = len(downloads)
            export_trigger.click()
            export_dialog = page.get_by_role("dialog", name="导出 Markdown", exact=True)
            expect(export_dialog).to_contain_text("个人经历")
            expect(export_dialog.get_by_role("button", name="取消", exact=True)).to_be_focused()
            assert export_dialog.evaluate("el => el.scrollWidth <= el.clientWidth")
            page.screenshot(path=str(output / f"S09-export-confirmation-{width}.png"))
            export_dialog.get_by_role("button", name="取消", exact=True).click()
            expect(export_trigger).to_be_focused()
            assert len(downloads) == count_before

            export_trigger.click()
            with page.expect_download() as received:
                export_dialog.get_by_role("button", name="确认导出", exact=True).click()
            received.value.save_as(output / "preparation-report.md")
            exported = (output / "preparation-report.md").read_text(encoding="utf-8")
            assert "# 面试准备提纲" in exported and "- [ ]" in exported and quote in exported
            assert len(downloads) == count_before + 1

        page.evaluate("""() => {
            window.printCalls = 0;
            window.print = () => {
                window.printCalls += 1;
                window.printDialogOpen = document.querySelector(".dialog") !== null;
            };
        }""")
        print_trigger = page.get_by_role("button", name="打印", exact=True)
        print_trigger.click()
        print_dialog = page.get_by_role("dialog", name="打印准备成果", exact=True)
        expect(print_dialog).to_contain_text("个人经历")
        page.keyboard.press("Escape")
        expect(print_trigger).to_be_focused()
        assert page.evaluate("window.printCalls || 0") == 0
        print_trigger.click()
        print_dialog.get_by_role("button", name="确认打印", exact=True).click()
        assert page.evaluate("window.printCalls") == 1
        assert page.evaluate("window.printDialogOpen") is False
        checks.append("export_and_print_confirmed_before_personal_content_leaves_report")
        page.get_by_role("button", name="加入准备计划", exact=True).click()
        expect(page.get_by_role("status")).to_contain_text("已加入 6 项准备行动")
        expect(page.get_by_role("button", name="已加入准备计划", exact=True)).to_be_disabled()
        expect(page.get_by_role("link", name="安排练习时间")).to_have_attribute(
            "href", "/preparation?view=pending"
        )
        assert len(imports) == 1
        page.reload()
        page.get_by_role("button", name="加入准备计划", exact=True).click()
        expect(page.get_by_role("status")).to_contain_text("保留了你的调整")
        expect(page.get_by_role("link", name="查看准备计划")).to_have_attribute(
            "href", "/preparation?view=all"
        )
        assert len(imports) == 2 and len(schedule["items"]) == 6
        checks.append("explicit_report_import_and_repeat_preserve_actions")
        mode["value"] = "import_conflict"
        page.reload()
        page.get_by_role("button", name="加入准备计划", exact=True).click()
        expect(page.locator("main").get_by_role("alert")).to_contain_text("计划已发生变化")
        expect(page.get_by_role("link", name="核对准备计划")).to_have_attribute(
            "href", "/preparation?view=all"
        )
        assert len(imports) == 3
        checks.append("import_conflict_keeps_report_without_automatic_retry")
        mode["value"] = "missing_locator"
        page.reload()
        trigger.click()
        expect(drawer).to_contain_text(quote)
        expect(drawer).to_contain_text("未提供可读定位信息")
        expect(drawer).to_contain_text("没有可打开的原文链接")
        expect(drawer.get_by_role("link")).to_have_count(0)
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert drawer.evaluate("el => el.scrollWidth <= el.clientWidth")
            page.screenshot(path=str(output / f"S10-missing-locator-{width}.png"))
        checks.append("missing_locator_preserves_excerpt_and_discloses_no_link")
        mode["value"] = "no_material"
        page.reload()
        expect(page.locator(".preparation-result")).to_have_count(3)
        assert (
            page.locator(".preparation-materials").get_by_text("相关资料待补充", exact=True).count()
            == 6
        )
        checks.append("no_material_retains_outputs_without_invented_citations")
        mode["value"] = "legacy"
        page.reload()
        expect(page.locator("#report-heading")).to_have_text("资料摘录整理")
        expect(page.locator(".preparation-result")).to_have_count(0)
        expect(page.get_by_role("button", name="加入准备计划", exact=True)).to_have_count(0)
        checks.append("legacy_extract_report_unchanged")
        mode["value"] = "invalid"
        page.reload()
        expect(page.locator("main").get_by_role("alert")).to_contain_text("准备成果暂时无法读取")
        expect(page.locator(".preparation-result")).to_have_count(0)
        checks.append("invalid_citation_rejected_without_substitute_report")
        assert not errors and not unexpected, (errors, unexpected)
        result = {
            "kind": "fixture_only_not_full_stack",
            "checks": checks,
            "page_errors": errors,
            "unexpected_api": unexpected,
        }
        (output / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(result, ensure_ascii=False))
    finally:
        browser.close()
