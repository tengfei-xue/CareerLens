"""Real HTTP browser driver; launched with the explicitly selected Playwright Python."""

import json
import sys
from pathlib import Path

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
task = config["task_id"]
api_origin = config["api_origin"]
web_origin = config["web_origin"]
writes, errors, forbidden = [], [], []


def response_record(response):
    req = response.request
    if req.method == "POST":
        writes.append(
            {
                "url": req.url,
                "status": response.status,
                "body": req.post_data_json,
                "origin": req.headers.get("origin"),
            }
        )


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", response_record)

    def reject_user_api(route):
        forbidden.append(route.request.url)
        route.abort()

    page.route("http://127.0.0.1:8000/**", reject_user_api)
    page.goto(f"{web_origin}/research/{task}/recovery")
    expect(page.get_by_role("heading", level=1)).to_have_text("任务已暂停", timeout=30000)
    resume = page.get_by_role("button", name="继续执行", exact=True)
    expect(resume).to_be_enabled()
    resume.click()
    dialog = page.get_by_role("dialog")
    page.keyboard.press("Escape")
    assert not writes
    resume.click()
    page.screenshot(path=str(output / "S12-real-resume-confirm-1440.png"), full_page=True)
    dialog.get_by_role("button", name="确认继续执行", exact=True).dblclick()
    expect(page.get_by_role("heading", level=1)).to_have_text("已排队，等待开始", timeout=30000)
    expect(resume).to_have_count(0)
    expect(page.get_by_text("任务已进入执行流程，进度会自动更新。", exact=True)).to_be_visible()
    expect(page.get_by_text("本页会自动刷新状态。", exact=False)).to_have_count(0)
    assert writes == [
        {
            "url": f"{api_origin}/v1/research-tasks/{task}/resume",
            "status": 204,
            "body": {"expected_version": config["version"]},
            "origin": web_origin,
        }
    ]
    replay = page.evaluate(
        """async ({url, version}) => {
      const response = await fetch(url, { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({expected_version: version}) });
      return { status: response.status, body: await response.json() };
    }""",
        {"url": f"{api_origin}/v1/research-tasks/{task}/resume", "version": config["version"]},
    )
    assert replay["status"] == 409
    assert replay["body"]["error"]["code"] == "TASK_VERSION_CONFLICT"
    page.set_viewport_size({"width": 390, "height": 850})
    page.screenshot(path=str(output / "S12-real-queued-390.png"), full_page=True)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors and not forbidden, (errors, forbidden)
    (output / "browser-result.json").write_text(
        json.dumps(
            {
                "kind": "real_http_browser",
                "writes": writes,
                "replay_status": replay["status"],
                "errors": errors,
                "forbidden": forbidden,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    close_browser(browser)
print("PASS: real HTTP resume browser acceptance")
