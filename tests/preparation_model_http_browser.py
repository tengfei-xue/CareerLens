"""Real HTTP confirmation, responsive consent and uncertain-response recovery."""

import json
import re
import sys
from pathlib import Path

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
errors, forbidden, decisions = [], [], []
with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.set_default_timeout(15000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "http://127.0.0.1:8000/**",
        lambda route: (forbidden.append(route.request.url), route.abort()),
    )

    def record(response):
        if response.request.method == "POST" and response.url.endswith("/model-plan/decision"):
            decisions.append({"status": response.status, "body": response.request.post_data_json})

    page.on("response", record)
    page.goto(
        f"{config['web_origin']}/research/new?roleId={config['role_id']}&draftId={config['draft_id']}"
    )
    expect(page.get_by_role("heading", name="开始准备", exact=True)).to_be_visible()
    page.get_by_role("button", name=re.compile(r"^(继续)?生成方案$")).click()
    plan_scope = page.get_by_role("region", name="本次方案", exact=True)
    if config["version"] in {"v4", "v5"}:
        questions = page.get_by_role(
            "region", name=re.compile(r"^(补充你的实际经历|再补充一点经历细节)$")
        )
        form = questions.locator("form")
        expect(form).to_be_visible(timeout=30000)
        expect(page.get_by_role("button", name="确认并开始任务", exact=True)).to_have_count(0)
        question_groups = form.locator("fieldset")
        for index in range(question_groups.count()):
            group = question_groups.nth(index)
            group.get_by_text("有相关经历" if index == 0 else "暂时跳过", exact=True).click()
        detail = form.locator("textarea").first
        detail.fill("Synthetic checkpoint exercise")
        questions.get_by_role("button", name="保存草稿", exact=True).click()
        expect(questions.get_by_text("草稿已保存", exact=False)).to_be_visible()
        page.reload()
        expect(detail).to_have_value("Synthetic checkpoint exercise")
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S08-model-questions-{width}.png"), full_page=True)
        if config["version"] == "v5":
            submit = questions.get_by_role("button", name="提交本批并继续", exact=True)
            submit.click()
            expect(questions).to_contain_text("第 2 / 3 批 · 已完成 1 批")
            expect(page.get_by_role("button", name="确认并开始任务", exact=True)).to_have_count(0)
            for group in question_groups.all():
                group.get_by_text("暂时跳过", exact=True).click()
            page.screenshot(path=str(output / "S08-model-follow-up-390.png"), full_page=True)
            submit.click()
        else:
            questions.get_by_role("button", name="提交回答并审阅方案", exact=True).click()
        expect(plan_scope).to_contain_text("Synthetic checkpoint exercise")
        assert not decisions
    expect(page.get_by_role("heading", name="确认准备方案", exact=True)).to_be_visible(
        timeout=30000
    )
    task_id = page.url.split("/research/")[1].split("/")[0]
    confirm = page.get_by_role("button", name="确认并开始任务", exact=True)
    expect(confirm).to_be_disabled()
    expect(plan_scope).to_contain_text(config["model"])
    for width in (1440, 768, 390):
        page.set_viewport_size({"width": width, "height": 1000})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if width == 390:
            consent_heading = page.get_by_role("heading", name="确认后开始执行", exact=True)
            box = consent_heading.bounding_box()
            assert box and box["width"] >= 240, box
        page.screenshot(path=str(output / f"S06-model-{width}.png"), full_page=True)
    page.get_by_role("button", name="数据使用说明", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("将发送至 ")
    expect(dialog).to_contain_text(f"（{config['model']}）处理")
    expect(dialog).to_contain_text("费用上限")
    expect(dialog).not_to_contain_text("不调用外部大模型")
    page.screenshot(path=str(output / "S06-model-disclosure-390.png"), full_page=True)
    page.get_by_role("button", name="关闭说明", exact=True).last.click()
    checkbox = page.get_by_role("checkbox", name="我已阅读并同意本次任务的数据使用说明")
    checkbox.check()
    expect(confirm).to_be_enabled()
    page.reload()
    expect(checkbox).not_to_be_checked()
    expect(confirm).to_be_disabled()
    checkbox.check()
    # Commit reaches the real server, then discard only its client-visible receipt.
    page.evaluate("""() => {
      const original = window.fetch; let once = true;
      window.fetch = async (url, init) => {
        const response = await original(url, init);
        if (String(url).endsWith('/model-plan/decision') && once) {
          once = false;
          await response.arrayBuffer();
          return new Response('{}', {status: 200, headers: {'Content-Type': 'application/json'}});
        }
        return response;
      };
    }""")
    confirm.click()
    page.wait_for_url(f"**/research/{task_id}", timeout=20000)
    assert len(decisions) == 1 and decisions[0]["status"] == 200, decisions
    assert set(decisions[0]["body"]) == {"revision", "digest", "decision"}
    page.goto(f"{config['web_origin']}/research/{task_id}/plan")
    expect(page.get_by_role("heading", name="准备方案", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="查看进度", exact=True)).to_be_visible()
    assert not errors and not forbidden, (errors, forbidden)
    (output / "consent-browser-result.json").write_text(
        json.dumps(
            dict(
                task_id=task_id,
                decisions=decisions,
                widths=[1440, 768, 390],
                errors=errors,
                forbidden=forbidden,
                real_http=True,
                synthetic_authorization=True,
                no_provider_call=True,
            )
        ),
        encoding="utf-8",
    )
    close_browser(browser)
