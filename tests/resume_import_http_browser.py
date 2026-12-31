"""Real resume parser/profile/preparation APIs, no intercepted business responses."""

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
checks, errors, forbidden, saves = [], [], [], []

with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.route(
        "http://127.0.0.1:8000/**",
        lambda route: (forbidden.append(route.request.url), route.abort()),
    )
    page.on(
        "request",
        lambda request: (
            saves.append(request.post_data_json)
            if request.url == config["api_origin"] + "/v1/profile/import-resume"
            else None
        ),
    )

    def api(path, *, method="GET", body=None):
        return page.evaluate(
            """async ({url,method,body}) => {
              const r = await fetch(url, {method, cache:'no-store',
                ...(body ? {headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {})});
              return {status:r.status,body:await r.json()};
            }""",
            {"url": config["api_origin"] + path, "method": method, "body": body},
        )

    def review():
        page.get_by_role("button", name="导入简历", exact=True).click()
        drawer = page.get_by_role("dialog", name="导入简历")
        drawer.get_by_label("选择简历文件").set_input_files(str(output / "resume.md"))
        with page.expect_response(lambda r: "/v1/profile/parse-resume?" in r.url) as parsed:
            drawer.get_by_role("button", name="解析简历", exact=True).click()
        assert parsed.value.status == 200
        assert parsed.value.headers["cache-control"] == "no-store"
        expect(drawer.get_by_role("heading", name="核对个人背景")).to_be_focused()
        drawer.get_by_role("region", name="第 1 段", exact=True).get_by_role("checkbox").uncheck()
        drawer.get_by_role("region", name="第 14 段", exact=True).get_by_label(
            "保存到"
        ).select_option("summary")
        return drawer

    try:
        page.goto(config["web_origin"] + "/profile")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("heading", name="我的背景", exact=True)).to_be_visible()
        page.get_by_role("button", name="导入简历", exact=True).click()
        drawer = page.get_by_role("dialog", name="导入简历")
        drawer.get_by_label("选择简历文件").set_input_files(str(output / "scan.pdf"))
        drawer.get_by_role("button", name="解析简历", exact=True).click()
        expect(drawer.get_by_role("alert")).to_contain_text("扫描版")
        assert api("/v1/profile")["body"]["revision"] == 1 and not saves
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        checks.append("real scanned PDF error leaves persisted background unchanged")

        drawer = review()
        before = api("/v1/profile")["body"]
        assert before["revision"] == 1 and len(before["content"]["work"]) == 1 and not saves
        expect(drawer.get_by_label("所在城市", exact=True)).to_have_value("杭州")
        drawer.get_by_label("期望方向", exact=True).fill("LangGraph 平台工程师")
        entry = drawer.get_by_role("region", name="第 2 段", exact=True)
        entry.get_by_label("经历名称").fill("已核对的 LangGraph 经历")
        entry.get_by_label("单位 / 组织").fill("用户核对组织")
        entry.get_by_label("内容", exact=True).fill(
            "LangGraph durable execution，完成 checkpoint recovery 故障恢复测试。"
        )
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            drawer.locator(":scope > .overflow-auto").evaluate("el => el.scrollTop = 0")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert drawer.evaluate("el => el.scrollWidth <= el.clientWidth")
            page.screenshot(path=str(output / f"S02-review-{width}.png"), full_page=True)
            entry.scroll_into_view_if_needed()
            page.screenshot(path=str(output / f"S02-review-fields-{width}.png"), full_page=True)
        checks.append("read-only real preview and responsive review at 1440/768/390")

        # A genuine second writer saves a new revision while review stays open.
        concurrent = before["content"]
        concurrent["basics"]["city"] = "苏州"
        concurrent["projects"].append(
            {
                "id": "other-window",
                "title": "另一窗口项目",
                "organization": "",
                "period": "",
                "description": "Python 项目",
            }
        )
        concurrent_request = page.evaluate("crypto.randomUUID()")
        assert (
            api(
                "/v1/profile",
                method="PUT",
                body={
                    "request_id": concurrent_request,
                    "expected_revision": 1,
                    "content": concurrent,
                },
            )["status"]
            == 200
        )
        drawer.get_by_role("button", name="确认并保存个人背景").click()
        expect(drawer.get_by_role("alert")).to_contain_text("其他位置更新")
        assert api("/v1/profile")["body"]["revision"] == 2
        drawer.get_by_role("button", name="读取最新背景并重新核对").click()
        expect(drawer.get_by_label("所在城市", exact=True)).to_have_value("苏州")
        expect(drawer.get_by_label("期望方向", exact=True)).to_have_value("LangGraph 平台工程师")
        expect(entry.get_by_label("单位 / 组织")).to_have_value("用户核对组织")
        drawer.get_by_role("button", name="确认并保存个人背景").click()
        expect(drawer).to_have_count(0)
        expect(page.get_by_role("button", name="导入简历", exact=True)).to_be_focused()
        saved = api("/v1/profile")["body"]
        assert saved["revision"] == 3
        assert saved["content"]["work"][0] == before["content"]["work"][0]
        assert len(saved["content"]["work"]) == 1
        assert saved["content"]["projects"][0] == concurrent["projects"][0]
        assert len(saved["content"]["projects"]) == 3
        reviewed = next(
            item
            for item in saved["content"]["projects"]
            if item["title"] == "已核对的 LangGraph 经历"
        )
        assert reviewed["organization"] == "用户核对组织"
        assert (
            reviewed["description"]
            == "LangGraph durable execution，完成 checkpoint recovery 故障恢复测试。"
        )
        assert saved["content"]["basics"]["summary"].count("LangGraph durable execution") == 1
        checks.append("real 409, explicit rebase, reviewed edits and concurrent additions retained")

        success_request = saves[-1]
        repeated = api("/v1/profile/import-resume", method="POST", body=success_request)
        assert repeated["status"] == 200 and repeated["body"]["revision"] == 3
        collision = json.loads(json.dumps(success_request))
        collision["content"]["basics"]["city"] = "北京"
        assert api("/v1/profile/import-resume", method="POST", body=collision)["status"] == 409
        assert (
            api(
                "/v1/profile/import-resume",
                method="POST",
                body={**success_request, "owner_id": "fake"},
            )["status"]
            == 422
        )
        assert api("/v1/profile")["body"] == saved
        page.reload()
        expect(
            page.get_by_role("heading", name="已核对的 LangGraph 经历", exact=True)
        ).to_be_visible()
        drawer = review()
        expect(
            drawer.get_by_text("所选内容已存在，没有需要保存的更改。", exact=True)
        ).to_be_visible()
        expect(drawer.get_by_role("button", name="确认并保存个人背景")).to_be_disabled()
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            page.evaluate("scrollTo(0,0)")
            page.screenshot(path=str(output / f"S02-imported-{width}.png"), full_page=True)
        assert not page.evaluate(
            "JSON.stringify({...localStorage,...sessionStorage})"
        ).__contains__("用户核对组织")
        checks.append(
            "persisted reload, exact retry idempotency, strict shape and duplicate import"
        )

        page.set_viewport_size({"width": 1440, "height": 1000})
        page.goto(config["web_origin"] + "/roles/" + config["role_id"])
        expect(page.get_by_role("heading", name="岗位要求与你的经历", exact=True)).to_be_visible(
            timeout=30000
        )
        expect(page.get_by_role("region", name="岗位要求与简历经历逐项对照")).to_contain_text(
            "已核对的 LangGraph 经历"
        )
        comparison = api(f"/v1/roles/{config['role_id']}/profile-comparison")["body"]
        assert comparison["profile_revision"] == 3
        assert any(
            e["title"] == "已核对的 LangGraph 经历"
            for item in comparison["requirements"]
            for e in item["profile_entries"]
        )
        page.get_by_role("main").get_by_role("link", name="开始准备", exact=True).click()
        expect(page.get_by_role("heading", name="本次准备重点")).to_be_visible(timeout=30000)
        with page.expect_request(
            lambda request: (
                request.method == "POST" and "profile_revision" in (request.post_data or "")
            )
        ) as draft_request:
            page.get_by_role("button", name=re.compile(r"^(继续)?生成方案$")).click()
        pinned = draft_request.value.post_data_json
        assert (pinned["role_revision"], pinned["profile_revision"]) == (1, 3), pinned
        expect(page.get_by_role("heading", name="确认准备方案", exact=True)).to_be_visible(
            timeout=30000
        )
        expect(page.get_by_role("region", name="本次方案", exact=True)).to_be_visible()
        page.get_by_text("查看本次参考的资料与背景片段", exact=True).click()
        expect(page.get_by_text("本次提问参考 5 段已保存的个人背景。", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="确认并开始任务")).to_be_disabled()
        path = urlparse(page.url).path.split("/")
        task_id = path[2]
        plan = api(f"/v1/research-tasks/{task_id}/plan")["body"]
        assert plan["snapshot"]["preparation"]["profile_revision"] == 3
        assert len(plan["snapshot"]["request"]["profile"]) == 5
        assert plan["snapshot"]["preparation"]["background_fragments_total"] == 5
        assert api("/v1/profile")["body"] == saved
        page.screenshot(path=str(output / "S06-resume-plan.png"), full_page=True)
        checks.append(
            "saved resume participates in comparison and bounded plan, complete profile retained"
        )
        assert not errors and not forbidden, (errors, forbidden)
        (output / "browser-result.json").write_text(
            json.dumps(
                {
                    "real_http": True,
                    "business_fixtures": False,
                    "checks": checks,
                    "page_errors": errors,
                    "forbidden_user_api": forbidden,
                    "task_id": task_id,
                    "profile_revision": saved["revision"],
                    "no_paid_model": True,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    finally:
        close_browser(browser)
