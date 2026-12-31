"""Explicit fixture UI checks; no request reaches a user API or database."""

import copy
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

origin = os.environ["SCHEDULE_WEB_ORIGIN"]
out = Path(os.environ["SCHEDULE_BROWSER_OUTPUT"])
out.mkdir(parents=True, exist_ok=True)
base = {
    "basics": {"city": "杭州", "target": "后端工程师", "summary": ""},
    "work": [
        {
            "id": "old",
            "title": "已有工作",
            "organization": "示例公司",
            "period": "2023 至今",
            "description": "保留的工作内容",
        }
    ],
    "projects": [],
    "learning": [],
}
preview = {
    "schema_version": "resume-preview-v1",
    "sha256": "a" * 64,
    "page_count": 1,
    "text": "工作经历\nPython 服务开发\n技能\nRedis、SQL",
    "basics": {"city": "上海", "target": "开发工程师", "summary": ""},
    "entries": [
        {
            "id": "resume-work",
            "section": "work",
            "title": "后端开发经历",
            "organization": "",
            "period": "2024 至今",
            "description": "使用 Python、FastAPI 开发服务",
        },
        {
            "id": "resume-skills",
            "section": "unassigned",
            "title": "Redis、SQL",
            "organization": "",
            "period": "",
            "description": "Redis、SQL",
        },
    ],
    "warnings": ["review_required"],
}
state = {"revision": 1, "content": copy.deepcopy(base), "mode": "normal"}
requests, errors, checks = [], [], []


def api(route):
    request = route.request
    path = request.url.split(":8000", 1)[-1]
    if request.method == "OPTIONS":
        route.fulfill(
            status=204,
            headers={
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
                "Access-Control-Allow-Headers": "content-type",
            },
        )
    elif path.startswith("/v1/profile/parse-resume"):
        requests.append(("parse", request.post_data))
        if state["mode"] == "scan":
            route.fulfill(status=422, json={"error": {"code": "RESUME_NO_TEXT"}})
        else:
            route.fulfill(json=preview)
    elif path == "/v1/profile/changes":
        route.fulfill(json=[])
    elif path.startswith("/v1/profile/changes?"):
        route.fulfill(json=[])
    elif path == "/v1/profile/import-resume" and request.method == "POST":
        body = request.post_data_json
        requests.append(("save", body))
        if state["mode"] == "save_failure":
            route.fulfill(status=503, json={})
        elif body["expected_revision"] != state["revision"]:
            route.fulfill(status=409, json={})
        else:
            state["content"] = body["content"]
            state["revision"] += 1
            route.fulfill(json={"revision": state["revision"], "content": state["content"]})
    elif path == "/v1/profile":
        route.fulfill(json={"revision": state["revision"], "content": state["content"]})
    else:
        route.fulfill(status=404, json={})


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, channel="msedge")
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.route("http://127.0.0.1:8000/**", api)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: dialog.accept())
    try:
        page.goto(origin + "/profile")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("button", name="导入简历", exact=True)).to_be_enabled()
        page.get_by_role("button", name="导入简历", exact=True).click()
        drawer = page.get_by_role("dialog", name="导入简历")
        drawer.get_by_label("选择简历文件").set_input_files(
            {"name": "resume.pdf", "mimeType": "application/pdf", "buffer": b"synthetic-scan"}
        )
        state["mode"] = "scan"
        drawer.get_by_role("button", name="解析简历", exact=True).click()
        expect(drawer.get_by_role("alert")).to_contain_text("扫描版")
        assert not [r for r in requests if r[0] == "save"]
        checks.append("scan error preserves picker, no profile write")
        state["mode"] = "normal"
        drawer.get_by_label("选择简历文件").set_input_files(
            {"name": "resume.md", "mimeType": "text/markdown", "buffer": b"synthetic resume"}
        )
        drawer.get_by_role("button", name="解析简历", exact=True).click()
        expect(drawer.get_by_role("heading", name="核对个人背景")).to_be_focused()
        expect(drawer.get_by_role("button", name="确认并保存个人背景")).to_be_disabled()
        drawer.get_by_role("region", name="第 2 段").get_by_label("保存到").select_option("summary")
        drawer.get_by_role("region", name="第 1 段").get_by_label("单位 / 组织").fill(
            "已核对的组织"
        )
        drawer.get_by_role("region", name="第 1 段").get_by_label("内容", exact=True).fill(
            "本人核对的 Python、FastAPI 经历"
        )
        drawer.get_by_label("期望方向", exact=True).fill("Python 平台工程师")
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            drawer.locator(".drawer-body").evaluate("el => el.scrollTop = 0")
            page.screenshot(path=str(out / f"resume-review-{width}.png"), full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert drawer.evaluate("el => el.scrollWidth <= el.clientWidth")
        checks.append("review at 1440/768/390, no horizontal overflow")
        state["mode"] = "save_failure"
        drawer.get_by_role("button", name="确认并保存个人背景").click()
        expect(drawer.get_by_role("alert")).to_contain_text("核对内容已保留")
        expect(
            drawer.get_by_role("region", name="第 1 段").get_by_label("内容", exact=True)
        ).to_have_value("本人核对的 Python、FastAPI 经历")
        state["mode"] = "normal"
        drawer.get_by_role("button", name="确认并保存个人背景").click()
        expect(drawer).to_have_count(0)
        expect(page.get_by_text("已有工作", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="导入简历", exact=True)).to_be_focused()
        saves = [r[1] for r in requests if r[0] == "save"]
        assert saves[0]["request_id"] == saves[1]["request_id"]
        assert state["content"]["basics"]["city"] == "杭州"
        assert state["content"]["basics"]["summary"] == "Redis、SQL"
        assert state["content"]["work"][0] == base["work"][0]
        assert state["content"]["work"][1]["organization"] == "已核对的组织"
        checks.append("retry same request, preserve existing work and reviewed skills")
        page.reload()
        expect(page.get_by_text("后端开发经历", exact=True)).to_be_visible()
        checks.append("saved profile reload")
        page.get_by_role("button", name="导入简历", exact=True).click()
        drawer.get_by_label("选择简历文件").set_input_files(
            {"name": "resume.txt", "mimeType": "text/plain", "buffer": b"synthetic resume"}
        )
        drawer.get_by_role("button", name="解析简历", exact=True).click()
        expect(drawer.get_by_role("heading", name="核对个人背景")).to_be_visible()
        drawer.get_by_role("region", name="第 2 段").get_by_label("保存到").select_option("summary")
        expect(
            drawer.get_by_text("所选内容已存在，没有需要保存的更改。", exact=True)
        ).to_be_visible()
        checks.append("reimport explains duplicate instead of duplicating experiences")
        drawer.get_by_label("期望方向", exact=True).fill("用户核对方向")
        state["revision"] += 1
        state["content"]["basics"]["city"] = "苏州"
        state["content"]["projects"].append(
            {
                "id": "other-tab",
                "title": "另一窗口添加的项目",
                "organization": "",
                "period": "",
                "description": "保留并发修改",
            }
        )
        drawer.get_by_role("button", name="确认并保存个人背景").click()
        expect(drawer.get_by_role("alert")).to_contain_text("其他位置更新")
        drawer.get_by_role("button", name="读取最新背景并重新核对").click()
        expect(drawer.get_by_label("所在城市", exact=True)).to_have_value("苏州")
        expect(drawer.get_by_label("期望方向", exact=True)).to_have_value("用户核对方向")
        drawer.get_by_role("button", name="确认并保存个人背景").click()
        expect(drawer).to_have_count(0)
        assert state["content"]["projects"][-1]["id"] == "other-tab"
        checks.append("409 rebase keeps reviewed edits and other-window changes")
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            if width == 390:
                expect(page.get_by_role("button", name="添加经历", exact=True)).to_have_count(1)
                savebar_color = page.locator(".profile-savebar").evaluate(
                    "el => getComputedStyle(el).backgroundColor"
                )
                assert not savebar_color.startswith("rgba("), savebar_color
            page.screenshot(path=str(out / f"profile-imported-{width}.png"), full_page=True)
        assert not errors, errors
        assert not page.evaluate("Object.keys(localStorage).some(k => /resume/i.test(k))")
        checks.append("no page errors and no persisted resume preview")
        (out / "result.json").write_text(
            json.dumps(
                {"checks": checks, "page_errors": errors, "synthetic_fixture": True},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(json.dumps({"passed": checks, "output": str(out)}, ensure_ascii=False))
    except Exception:
        page.screenshot(path=str(out / "failure.png"), full_page=True)
        (out / "failure.html").write_text(page.content(), encoding="utf-8")
        raise
    finally:
        browser.close()
