"""Real API browser driver for persisted preparation output, no API fixtures."""

import json
import re
import sys
from pathlib import Path

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
errors, forbidden, responses = [], [], []

with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "http://127.0.0.1:8000/**",
        lambda route: (forbidden.append(route.request.url), route.abort()),
    )
    page.on(
        "response",
        lambda response: (
            responses.append(response.status)
            if response.url.startswith(config["api_origin"])
            else None
        ),
    )
    try:
        page.goto(f"{config['web_origin']}/research/{config['task_id']}/report")
        expect(page.get_by_role("heading", name="岗位要求与准备建议", exact=True)).to_be_visible(
            timeout=30000
        )
        report = page.evaluate(
            "async (url) => (await fetch(url)).json()",
            f"{config['api_origin']}/v1/research-tasks/{config['task_id']}/report",
        )
        assert report["body_json"]["preparation"]["draft_digest"] == config["draft_digest"]
        sections = report["body_json"]["preparation"]["sections"]
        assert [section["kind"] for section in sections] == [
            "gap_report",
            "skill_recommendations",
            "interview_checklist",
        ], sections
        items = [item for section in sections for item in section["items"]]
        assert len(items) == 6, items
        requirement_lines = {item["requirement_line"] for item in items}
        results = page.locator("#preparation-gap_report")
        expect(results.locator(":scope > ol > li")).to_have_count(len(requirement_lines))
        trigger = page.get_by_role("button", name=re.compile(r"^查看引用出处（\d+）$")).first
        trigger.click()
        citation = page.get_by_role("dialog")
        expect(citation).to_contain_text("LangGraph")
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert citation.evaluate("node => node.scrollWidth <= node.clientWidth")
            claim = citation.locator("p").first
            assert claim.evaluate("node => node.scrollWidth <= node.clientWidth"), width
            page.screenshot(path=str(output / f"S10-real-{width}.png"))
        page.keyboard.press("Escape")
        expect(trigger).to_be_focused()
        page.locator("summary").filter(has_text="导出").click()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        with page.expect_download() as received:
            page.get_by_role("button", name="导出 Markdown", exact=True).click()
            page.get_by_role("dialog", name="导出 Markdown", exact=True).get_by_role(
                "button", name="确认导出", exact=True
            ).click()
        received.value.save_as(output / "report.md")
        document = (output / "report.md").read_text(encoding="utf-8")
        for term in (
            "岗位要求与简历经历对照",
            "技能提升建议",
            "准备清单",
            "- [ ]",
            "LangGraph",
        ):
            assert term in document
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            page.evaluate("scrollTo(0,0)")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S09-real-{width}.png"), full_page=True)
        assert (
            not errors and not forbidden and responses and all(code == 200 for code in responses)
        ), (errors, forbidden, responses)
        (output / "browser-result.json").write_text(
            json.dumps(
                {
                    "real_http": True,
                    "api_fixtures": False,
                    "api_statuses": responses,
                    "page_errors": errors,
                    "forbidden_user_api": forbidden,
                    "outputs": 3,
                    "items": 6,
                    "download": True,
                    "evidence_drawer": True,
                }
            ),
            encoding="utf-8",
        )
    finally:
        close_browser(browser)
