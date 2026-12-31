"""S08 real HTTP draft, refresh, unknown response and exactly-once continuation."""

import json
import re
import sys
from pathlib import Path

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
path = f"/v1/research-tasks/{config['task_id']}/interaction"
writes, errors, forbidden = [], [], []
with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "http://127.0.0.1:8000/**",
        lambda route: (forbidden.append(route.request.url), route.abort()),
    )

    def record(response):
        if response.request.method in {"PUT", "POST"} and path in response.url:
            writes.append({"status": response.status, "body": response.request.post_data_json})

    page.on("response", record)
    page.goto(f"{config['web_origin']}/research/{config['task_id']}")
    region = page.get_by_role("region", name=re.compile("^(补充你的实际经历|再补充一点经历细节)$"))
    headline = page.get_by_role("heading", level=1)
    expect(region).to_be_visible(timeout=30000)
    expect(region.locator("fieldset")).to_have_count(1)
    expect(headline).to_have_text("等待你补充相关经历")
    expect(headline.locator("xpath=../..").get_by_text("等待你补充", exact=True)).to_be_visible()
    expect(page.get_by_role("region", name="执行阶段", exact=True)).to_contain_text(
        "等你补充经历后继续。"
    )
    expect(region).to_contain_text("补充只用于当前任务；保存到个人背景前会另行确认。")
    profile_link = region.get_by_role("link", name="编辑个人背景（在新标签页打开）", exact=True)
    expect(profile_link).to_have_attribute("href", "/profile")
    expect(profile_link).to_have_attribute("target", "_blank")
    submit = region.get_by_role("button", name="提交本批并继续", exact=True)
    expect(submit).to_be_enabled()
    submit.click()
    expect(region.get_by_role("alert")).to_contain_text("还有题目缺少经历描述")
    assert not writes
    region.get_by_label("有相关经历", exact=True).check()
    expect(submit).to_be_enabled()
    submit.click()
    expect(region.get_by_role("alert")).to_contain_text("还有题目缺少经历描述")
    expect(region.get_by_role("textbox")).to_be_focused()
    assert not writes
    region.get_by_role("textbox").fill("浏览器合成经历：实现过检查点与异常恢复。")
    region.get_by_role("button", name="保存草稿", exact=True).click()
    expect(region.get_by_role("status")).to_contain_text("草稿已保存")
    page.reload()
    expect(region.get_by_role("textbox")).to_have_value(
        "浏览器合成经历：实现过检查点与异常恢复。", timeout=30000
    )
    unsaved = "浏览器合成经历：打开个人背景时保留这条未保存草稿。"
    region.get_by_role("textbox").fill(unsaved)
    with page.expect_popup() as popup_info:
        profile_link.click()
    profile_page = popup_info.value
    profile_page.wait_for_url("**/profile", timeout=30000)
    expect(region.get_by_role("textbox")).to_have_value(unsaved)
    profile_page.close()
    assert len(writes) == 1
    for width in (1440, 768, 390):
        page.set_viewport_size({"width": width, "height": 1000})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(output / f"S08-questions-{width}.png"), full_page=True)
    submit.click()
    expect(region).to_contain_text("第 2 / 3 批")
    expect(headline).to_have_text("等待你补充相关经历")
    page.reload()
    expect(region).to_contain_text("第 2 / 3 批")
    region.get_by_label("有相关经历", exact=True).check()
    region.get_by_role("textbox").fill("浏览器合成职责：负责异常恢复测试。")
    submit.click()
    expect(region).to_contain_text("第 3 / 3 批")
    expect(headline).to_have_text("等待你补充相关经历")
    region.get_by_label("有相关经历", exact=True).check()
    region.get_by_role("textbox").fill("浏览器合成结果：重启后通过检查点回读。")
    submit = region.get_by_role("button", name="提交回答，继续执行", exact=True)
    # Hold the last real waiting status until retry so periodic polling cannot
    # resolve the ambiguity first. Both submissions still reach the real API.
    page.evaluate(
        """async ({path, statusUrl}) => {
      const original = window.fetch;
      const waiting = await original(statusUrl, {cache: 'no-store'});
      if ((await waiting.clone().json()).status !== 'waiting_user') {
        throw new Error('Expected persisted waiting status before submission');
      }
      let submissions = 0;
      window.fetch = async (url, init) => {
        if (String(url) === statusUrl && submissions < 2) return waiting.clone();
        const response = await original(url, init);
        if (String(url).endsWith(path + '/submit')) {
          submissions += 1;
          if (submissions === 1) return new Response('{}', {status: 200});
        }
        return response;
      };
    }""",
        {"path": path, "statusUrl": config["api_origin"] + path.removesuffix("/interaction")},
    )
    submit.click()
    expect(region.get_by_role("alert")).to_contain_text("尚未确认提交结果")
    retry = region.get_by_role("button", name="使用原请求核对提交结果", exact=True)
    expect(retry).to_be_enabled()
    retry.click()
    expect(headline).to_contain_text("已排队", timeout=15000)
    assert len(writes) == 5
    assert [entry["body"]["batch_no"] for entry in writes] == [1, 1, 2, 3, 3]
    assert writes[-2] == writes[-1] and writes[-1]["status"] == 200
    assert not errors and not forbidden, (errors, forbidden)
    (output / "questions-browser-result.json").write_text(
        json.dumps(
            {
                "draft_refresh": True,
                "same_request_replay": True,
                "real_http": True,
                "widths": [1440, 768, 390],
                "errors": errors,
                "forbidden": forbidden,
                "writes": writes,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    close_browser(browser)
