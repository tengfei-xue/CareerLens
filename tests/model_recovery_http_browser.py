"""Real HTTP recovery plus explicit corrupt-client-response fault injection."""

import json
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
task = config["task_id"]
api = config["api_origin"]
web = config["web_origin"]
path = f"/v1/research-tasks/{task}/model-publish-recovery"
storage = f"cr-model-recovery-v1:{task}"
writes, errors, forbidden = [], [], []


def record(response):
    if response.request.method == "POST" and response.url == api + path:
        writes.append({"status": response.status, "body": response.request.post_data_json})


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", record)

    def reject(route):
        forbidden.append(route.request.url)
        route.abort()

    page.route("http://127.0.0.1:8000/**", reject)
    page.goto(f"{web}/research/{task}/recovery")
    region = page.get_by_role("region", name="报告发布恢复")
    trigger = region.get_by_role("button", name="重新核对并发布报告", exact=True)
    expect(trigger).to_be_enabled(timeout=30000)
    expect(page.get_by_role("heading", level=1)).to_have_text("等待恢复处理")
    expect(page.get_by_text("系统会按计划重试。", exact=False)).to_have_count(0)
    page.screenshot(path=str(output / "S12-model-ready-1440.png"), full_page=True)
    trigger.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("不会重新调用模型")
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(trigger).to_be_focused()
    assert not writes
    assert page.evaluate("key => sessionStorage.getItem(key)", storage) is None
    page.evaluate("key => sessionStorage.setItem(key, '{broken')", storage)
    page.reload()
    repair = region.get_by_role("button", name="修复本地恢复记录", exact=True)
    expect(repair).to_be_enabled(timeout=30000)
    repair.click()
    page.get_by_role("dialog").get_by_role("button", name="清理并重新核对", exact=True).click()
    expect(trigger).to_be_enabled(timeout=30000)
    assert not writes
    assert page.evaluate("key => sessionStorage.getItem(key)", storage) is None
    for width in (768, 390):
        page.set_viewport_size({"width": width, "height": 950})
        trigger.click()
        expect(dialog).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(output / f"S12-model-confirm-{width}.png"), full_page=True)
        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        assert region.get_by_role("heading", name="报告发布", exact=True).evaluate(
            "node => node.getBoundingClientRect().height <= parseFloat(getComputedStyle(node).lineHeight) + 1"
        )

    # Preserve the browser request and genuine server write; only replace its
    # client-visible body after capturing the committed receipt.
    page.evaluate(
        """({path, storage}) => {
          const original = window.fetch;
          window.fetch = async (input, init) => {
            const url = typeof input === 'string' ? input : input.url;
            if (url.endsWith(path) && init?.method === 'POST') {
              window.beforeRecoverySend = sessionStorage.getItem(storage);
              const response = await original(input, init);
              window.firstRecoveryReceipt = await response.clone().json();
              return new Response('{}', {status: 200, headers: {'Content-Type': 'application/json'}});
            }
            return original(input, init);
          };
        }""",
        {"path": path, "storage": storage},
    )
    trigger.click()
    dialog.get_by_role("button", name="确认恢复发布", exact=True).dblclick()
    expect(region.get_by_role("status")).to_contain_text("恢复结果暂未确认", timeout=30000)
    assert len(writes) == 1 and writes[0]["status"] == 200
    pending = page.evaluate("key => JSON.parse(sessionStorage.getItem(key))", storage)
    assert pending == json.loads(page.evaluate("window.beforeRecoverySend"))
    first = page.evaluate("window.firstRecoveryReceipt")
    assert first["resume_no"] == 1
    expect(region.get_by_role("status")).to_be_focused()
    page.screenshot(path=str(output / "S12-model-unknown-390.png"), full_page=True)
    page.reload()
    retry = region.get_by_role("button", name="使用原请求核对结果", exact=True)
    expect(retry).to_be_enabled(timeout=30000)
    assert len(writes) == 1
    with page.expect_response(
        lambda response: response.url == api + path and response.request.method == "POST"
    ) as replay:
        retry.dblclick()
    assert replay.value.json() == first
    expect(region.get_by_role("status")).to_contain_text("恢复请求已确认", timeout=30000)
    assert len(writes) == 2 and writes[0] == writes[1]
    assert page.evaluate("key => sessionStorage.getItem(key)", storage) is None
    for width in (1440, 768, 390):
        page.set_viewport_size({"width": width, "height": 950})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(output / f"S12-model-confirmed-{width}.png"), full_page=True)
    # Another tab has advanced the cycle. A definitely rejected stale key must
    # not permanently occupy the UI after its authoritative 409.
    stale = {**pending, "requestId": "55555555-5555-4555-8555-555555555555"}
    page.evaluate(
        "({key, value}) => sessionStorage.setItem(key, JSON.stringify(value))",
        {"key": storage, "value": stale},
    )
    page.reload()
    expect(retry).to_be_enabled(timeout=30000)
    retry.click()
    expect(region.get_by_role("status")).to_contain_text("不适用于当前恢复轮次", timeout=30000)
    expect(retry).to_have_count(0)
    assert len(writes) == 3 and writes[2]["status"] == 409
    assert page.evaluate("key => sessionStorage.getItem(key)", storage) is None
    assert not errors and not forbidden, (errors, forbidden)
    (output / "browser-result.json").write_text(
        json.dumps(
            {
                "kind": "real_http_model_recovery",
                "writes": writes,
                "errors": errors,
                "forbidden": forbidden,
                "same_receipt_after_reload": True,
                "storage_before_send": True,
                "cancel_no_write": True,
                "corrupt_storage_repair_no_write": True,
                "rejected_stale_key_released": True,
                "widths": [1440, 768, 390],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    browser.close()
print("PASS: real HTTP model recovery browser acceptance")
