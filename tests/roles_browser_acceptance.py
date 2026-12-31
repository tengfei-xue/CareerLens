"""Fixture-based roles UI regression. Requires a running Web server and Python Playwright.

python tests/roles_browser_acceptance.py --base-url http://127.0.0.1:3017
No live API is called: browser routes provide explicit synthetic test data.
"""

import argparse
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--base-url", default="http://127.0.0.1:3017")
parser.add_argument("--output", type=Path, default=Path(".local/roles-browser-qa"))
args = parser.parse_args()
OUT = args.output
OUT.mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, channel="msedge")
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.add_init_script(
            """(() => {
              const nativeFetch = window.fetch.bind(window);
              const held = new Set();
              const resolvers = new Map();
              window.__holdRoleContext = (id) => held.add(id);
              window.__releaseRoleContext = (id) => {
                held.delete(id);
                resolvers.get(id)?.();
                resolvers.delete(id);
              };
              window.fetch = async (input, init) => {
                const response = await nativeFetch(input, init);
                const url = typeof input === "string" ? input : input.url;
                const match = url.match(/\\/v1\\/roles\\/([^/?]+)\\/preparation-context(?:[?#]|$)/);
                const id = match ? decodeURIComponent(match[1]) : null;
                if (id && held.has(id)) {
                  await new Promise((resolve) => resolvers.set(id, resolve));
                }
                return response;
              };
            })();"""
        )
        page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
        records = {}
        replay = {}
        attempts = []
        state = {"list_failure": True, "lose_response": True}
        stamp = datetime.now(UTC).isoformat()
        source = "https://www.nowcoder.com/jobs/detail/475531"
        saved_job = {
            "id": "00000000-0000-5000-8000-000000000021",
            "revision": 1,
            "title": "牛客测试开发岗位",
            "company": "示例公司",
            "location": "重庆",
            "description": "熟悉 Python",
            "source_kind": "platform",
            "source_url": source,
            "content_sha256": "b" * 64,
            "created_at": stamp,
            "archived": False,
        }
        second_role = {
            **saved_job,
            "id": "00000000-0000-5000-8000-000000000031",
            "revision": 1,
            "title": "Data Platform Engineer",
            "company": "Example Infra",
            "location": "北京",
            "description": "熟悉 Kafka Streaming 与 SQL",
            "source_kind": "manual",
            "source_url": None,
            "content_sha256": "e" * 64,
        }
        run = {
            "id": "00000000-0000-4000-8000-000000000022",
            "query": "测试开发",
            "city": "重庆",
            "status": "succeeded",
            "error_code": None,
            "scanned_count": 1,
            "skipped_count": 0,
            "discovered_count": 1,
            "created_at": stamp,
            "updated_at": stamp,
        }
        job_saves = []
        incomplete_profile_discovery_calls = []
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def api(route):
            req = route.request
            path = urlsplit(req.url).path
            if state.get("incomplete_profile"):
                if path == "/v1/profile":
                    route.fulfill(
                        json={"revision": 1, "content": {"basics": {"summary": "示例职业概况"}}}
                    )
                    return
                if path == "/v1/profile/changes":
                    route.fulfill(json=[])
                    return
                if path == "/v1/profile/job-intent":
                    route.fulfill(
                        json={
                            "schema_version": "job-intent-suggestion-v1",
                            "profile_revision": 1,
                            "status": "insufficient",
                            "target": None,
                            "candidates": [],
                        }
                    )
                    return
                if req.method == "POST" and path in {"/v1/jobs/discover", "/v1/roles/discover"}:
                    incomplete_profile_discovery_calls.append(path)
            if state.get("nowcoder"):
                if path == "/v1/profile":
                    route.fulfill(
                        json={
                            "revision": 1,
                            "content": {
                                "basics": {
                                    "city": "重庆",
                                    "target": "测试开发",
                                    "summary": "开发测试工具",
                                },
                                "work": [],
                                "projects": [],
                                "learning": [],
                            },
                        }
                    )
                    return
                if path == "/v1/profile/job-intent":
                    route.fulfill(
                        json={
                            "schema_version": "job-intent-suggestion-v1",
                            "profile_revision": 1,
                            "status": "confirmed",
                            "target": "测试开发",
                            "candidates": [],
                        }
                    )
                    return
                if path == "/v1/jobs":
                    route.fulfill(
                        json={
                            "schema_version": "job-discovery-snapshot-v1",
                            "comparison_available": True,
                            "platforms": [
                                {
                                    "platform": "nowcoder",
                                    "status": "available",
                                    "error_code": None,
                                    "last_success_at": stamp,
                                    "last_success_run": run,
                                    "latest_run": run,
                                    "records": [
                                        {
                                            "platform": "nowcoder",
                                            "platform_job_id": 475531,
                                            "title": saved_job["title"],
                                            "company": saved_job["company"],
                                            "city": "重庆",
                                            "salary": None,
                                            "requirements": "熟悉 Python",
                                            "recommendation_reason": {
                                                "skill": "Python",
                                                "profile_title": "Python 项目",
                                            },
                                            "duties": "负责测试设计",
                                            "career": "测试开发",
                                            "source_url": source,
                                            "fetched_at": stamp,
                                            "deliver_end": None,
                                            "status": "unknown",
                                        }
                                    ],
                                }
                            ],
                        }
                    )
                    return
                if path == "/v1/jobs/nowcoder/475531/comparison":
                    route.fulfill(
                        json={
                            "job_id": 475531,
                            "fetched_at": stamp,
                            "profile_revision": 1,
                            "requirements": [
                                {
                                    "line": 1,
                                    "text": "熟悉 Python 与 FastAPI",
                                    "status": "related_background",
                                    "profile_entries": [{"id": "1", "title": "Python 项目"}],
                                }
                            ],
                        }
                    )
                    return
                if path == "/v1/jobs/nowcoder/475531/save":
                    job_saves.append(req.post_data_json)
                    records[saved_job["id"]] = saved_job
                    records[second_role["id"]] = second_role
                    route.fulfill(json=saved_job)
                    return
                if path == "/v1/roles/discover":
                    route.fulfill(status=503, json={})
                    return
                if path.endswith("/preparation-context"):
                    selected_id = path.split("/")[-2]
                    selected_role = records.get(selected_id)
                    if selected_role is None:
                        route.fulfill(status=404, json={})
                        return
                    is_second = selected_id == second_role["id"]
                    requirement_text = (
                        "熟悉 Kafka Streaming 与 SQL"
                        if is_second
                        else ("熟悉 Python 与 FastAPI，能维护自动化测试")
                    )
                    mentioned = "Kafka" if is_second else "Python"
                    missing = "Spark" if is_second else "FastAPI"
                    route.fulfill(
                        json={
                            "schema_version": "role-preparation-context-v1",
                            "role": selected_role,
                            "profile": {"revision": 1, "content_sha256": "c" * 64},
                            "comparison": {
                                "schema_version": "role-profile-comparison-v1",
                                "role_id": selected_role["id"],
                                "role_revision": selected_role["revision"],
                                "role_sha256": selected_role["content_sha256"],
                                "profile_revision": 1,
                                "profile_sha256": "c" * 64,
                                "requirements": [
                                    {
                                        "line": 1,
                                        "text": requirement_text,
                                        "status": "related_background",
                                        "profile_entries": [],
                                        "skill_coverage": [
                                            {"name": mentioned, "mentioned": True},
                                            {"name": missing, "mentioned": False},
                                        ],
                                    }
                                ],
                                "summary": {
                                    "requirement_count": 1,
                                    "related_background_count": 1,
                                    "not_mentioned_count": 0,
                                },
                                "comparison_sha256": "d" * 64,
                                "interpretation": "not_mentioned_means_unknown",
                            },
                        }
                    )
                    return
            if "/v1/profile" in req.url:
                route.fulfill(status=503, json={})
                return
            if "/v1/roles" not in req.url:
                route.fulfill(status=503, json={})
                return
            if req.method == "OPTIONS":
                route.fulfill(
                    status=200,
                    headers={
                        "Access-Control-Allow-Origin": args.base_url.rstrip("/"),
                        "Access-Control-Allow-Methods": "GET,PUT,OPTIONS",
                        "Access-Control-Allow-Headers": "content-type",
                    },
                )
                return
            if req.method == "POST" and req.url.endswith("/v1/roles/parse"):
                route.fulfill(
                    status=422,
                    json={"error": {"code": "ROBOTS_DISALLOWED", "message": "synthetic"}},
                )
                return
            if req.method == "PUT":
                payload = req.post_data_json
                attempts.append(payload)
                rid = payload["role_id"]
                if payload["request_id"] in replay:
                    result = replay[payload["request_id"]]
                else:
                    old = records.get(rid)
                    if payload["expected_revision"] != (old["revision"] if old else 0):
                        route.fulfill(status=409, json={})
                        return
                    result = {
                        k: v
                        for k, v in payload.items()
                        if k not in ["role_id", "request_id", "expected_revision"]
                    }
                    result.update(
                        id=rid,
                        revision=payload["expected_revision"] + 1,
                        archived=payload.get("archived", False),
                        content_sha256="a" * 64,
                        created_at="2026-11-15T14:00:00Z",
                    )
                    records[rid] = result
                    replay[payload["request_id"]] = result
                if state["lose_response"]:
                    state["lose_response"] = False
                    route.abort()
                    return
                route.fulfill(json=result)
                return
            if state["list_failure"]:
                route.fulfill(status=503, json={})
                return
            if req.url.rstrip("/").split("/")[-1].split("?")[0] == "roles":
                archived = "archived=true" in req.url
                route.fulfill(json=[v for v in records.values() if v["archived"] == archived])
                return
            rid = req.url.split("/")[-1]
            route.fulfill(json=records[rid])

        page.route("http://127.0.0.1:8000/**", api)
        page.goto(args.base_url.rstrip("/") + "/roles")
        role_notice = page.get_by_role("alert").filter(has_text="岗位读取或操作未完成")
        expect(role_notice).to_contain_text("暂时无法读取岗位")
        saved_tab = page.get_by_role("button", name="我的岗位")
        saved_tab.click()
        expect(saved_tab).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_text("还没有添加岗位", exact=True)).to_have_count(0)
        state["list_failure"] = False
        page.get_by_role("button", name="重新读取岗位").click()
        expect(page.get_by_text("还没有添加岗位", exact=True)).to_be_visible()
        page.get_by_role("button", name="添加岗位", exact=True).first.click()
        dialog = page.get_by_role("dialog", name="添加心仪岗位")
        expect(dialog).to_be_visible()
        page.get_by_label("招聘页面链接", exact=True).fill(
            "https://www.nowcoder.com/search?query=backend"
        )
        dialog.get_by_role("button", name="解析岗位", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("不允许自动读取")
        expect(page.get_by_label("招聘页面链接（选填）", exact=True)).to_have_value(
            "https://www.nowcoder.com/search?query=backend"
        )
        expect(page.get_by_label("岗位名称", exact=True)).to_be_visible()
        page.once("dialog", lambda alert: alert.accept())
        page.get_by_role("button", name="取消", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(0)

        page.get_by_role("button", name="添加岗位", exact=True).first.click()
        dialog = page.get_by_role("dialog", name="添加心仪岗位")
        expect(dialog).to_be_visible()
        page.get_by_role("button", name="手动填写", exact=True).click()
        title = page.get_by_label("岗位名称", exact=True)
        title.press_sequentially("QA backend role", delay=35)
        expect(title).to_be_focused()
        expect(title).to_have_value("QA backend role")
        page.get_by_label("岗位城市（选填）", exact=True).fill("杭州")
        page.get_by_label("岗位要求", exact=True).fill("Python service development and PostgreSQL")
        page.get_by_role("button", name="保存岗位", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("保存失败")
        expect(title).to_have_value("QA backend role")
        page.get_by_role("button", name="保存岗位", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page.get_by_text("QA backend role", exact=True)).to_be_visible()
        assert attempts[0] == attempts[1], "lost-response retry changed identity"
        assert len(records) == 1
        assert attempts[0]["location"] == "杭州"
        assert page.evaluate('localStorage.getItem("cr.workspace.roles.v1")') is None
        page.screenshot(path=str(OUT / "roles-desktop.png"), full_page=True)
        page.on("dialog", lambda d: d.accept())
        page.get_by_role("button", name="归档", exact=True).click()
        expect(page.get_by_text("QA backend role", exact=True)).to_have_count(0)
        page.get_by_role("button", name="已归档", exact=True).click()
        expect(page.get_by_text("QA backend role", exact=True)).to_be_visible()
        page.get_by_role("button", name="恢复", exact=True).click()
        expect(page.get_by_text("QA backend role", exact=True)).to_have_count(0)
        page.get_by_role("button", name="当前关注", exact=True).click()
        expect(page.get_by_text("QA backend role", exact=True)).to_be_visible()
        page.get_by_role("button", name="编辑", exact=True).click()
        page.get_by_label("岗位名称", exact=True).fill("unsaved edit")
        page.get_by_role("button", name="取消", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        assert next(iter(records.values()))["title"] == "QA backend role"
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.get_by_text("暂时无法读取个人背景", exact=True)).to_be_visible()
        page.screenshot(path=str(OUT / "roles-mobile.png"), full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "mobile horizontal overflow"
        )
        state["nowcoder"] = True
        page.reload()
        expect(saved_tab).to_have_attribute("aria-pressed", "true")
        recommendations = page.get_by_role("button", name="岗位推荐", exact=True)
        recommendations.click()
        expect(recommendations).to_have_attribute("aria-pressed", "true")
        row = page.locator(".nowcoder-job-row")
        expect(row.get_by_role("link", name=saved_job["title"])).to_have_attribute("href", source)
        expect(page.get_by_text("牛客公开岗位", exact=True)).to_be_visible()
        expect(page.get_by_text("BOSS直聘", exact=False)).to_have_count(0)
        expect(page.get_by_text("Jobicy", exact=False)).to_have_count(0)
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 844})
            expect(row.get_by_text("背景提到 Python（Python 项目）", exact=True)).to_be_visible()
            row.get_by_role("button", name="查看能力差距").click()
            drawer = page.get_by_role("dialog", name=saved_job["title"])
            expect(drawer.get_by_text("熟悉 Python 与 FastAPI", exact=True)).to_be_visible()
            expect(drawer.get_by_text("Python 项目", exact=True)).to_be_visible()
            assert not job_saves
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(OUT / f"nowcoder-compare-{width}.png"), full_page=True)
            page.keyboard.press("Escape")
            expect(drawer).to_have_count(0)
            expect(row.get_by_role("button", name="查看能力差距")).to_be_focused()
        row.get_by_role("button", name="加入我的岗位").click()
        gap = row.get_by_role("link", name="查看能力差距")
        expect(gap).to_have_attribute("href", "/roles/" + saved_job["id"])
        expect(row.get_by_role("link", name="设置面试准备")).to_have_attribute(
            "href",
            "/research/new?roleId=" + saved_job["id"],
        )
        assert len(job_saves) == 1 and set(job_saves[0]) == {"request_id", "fetched_at"}
        assert job_saves[0]["fetched_at"] == stamp
        page.reload()
        expect(gap).to_be_visible()
        for width in (390, 1440):
            page.set_viewport_size({"width": width, "height": 1000})
            page.evaluate("window.scrollTo(0, 0)")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(OUT / f"nowcoder-saved-{width}.png"), full_page=True)
        gap.click()
        expect(page.get_by_role("heading", name="岗位匹配与能力差距")).to_be_visible()
        row = page.locator(".role-requirement-row").first
        expect(row.get_by_text("已提及：Python")).to_be_visible()
        expect(row.get_by_text("未提及：FastAPI")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(OUT / "S04-skill-gap-1440.png"), full_page=True)
        for width in (768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            copy = row.locator(".role-requirement-copy").bounding_box()
            match = row.locator(".role-requirement-match").bounding_box()
            assert match["y"] >= copy["y"] + copy["height"], (width, copy, match)
            assert copy["width"] == match["width"], (width, copy, match)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(OUT / f"S04-skill-gap-{width}.png"), full_page=True)
        second_link = page.locator(".role-match-index-item").filter(
            has_text="Data Platform Engineer"
        )
        expect(second_link).to_be_visible()
        page.evaluate(f"window.__holdRoleContext('{second_role['id']}')")
        second_link.click()
        expect(page).to_have_url(args.base_url.rstrip("/") + "/roles/" + second_role["id"])
        expect(page.get_by_text("正在读取目标岗位与个人背景…", exact=True)).to_be_visible()
        expect(
            page.get_by_text("熟悉 Python 与 FastAPI，能维护自动化测试", exact=True)
        ).to_have_count(0)
        page.go_back()
        expect(page).to_have_url(args.base_url.rstrip("/") + "/roles/" + saved_job["id"])
        expect(
            page.get_by_text("熟悉 Python 与 FastAPI，能维护自动化测试", exact=True)
        ).to_be_visible()
        page.evaluate(f"window.__releaseRoleContext('{second_role['id']}')")
        expect(
            page.get_by_text("熟悉 Python 与 FastAPI，能维护自动化测试", exact=True)
        ).to_be_visible()
        expect(page.get_by_text("熟悉 Kafka Streaming 与 SQL", exact=True)).to_have_count(0)
        state["incomplete_profile"] = True
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            page.goto(args.base_url.rstrip("/") + "/profile")
            expect(page.get_by_text("示例职业概况", exact=True)).to_be_visible()
            expect(page.locator(".profile-notice.is-error")).to_have_count(0)
            page.goto(args.base_url.rstrip("/") + "/roles")
            expect(page.get_by_role("heading", name="还不能可靠判断求职方向")).to_be_visible()
            expect(page.get_by_text("暂时无法读取求职方向", exact=True)).to_have_count(0)
        assert not incomplete_profile_discovery_calls, incomplete_profile_discovery_calls
        assert not errors, errors
        print(
            "PASS fixture UI: incomplete profile renders and insufficient intent stays actionable"
        )
        print("PASS fixture UI: Nowcoder save, gap and preparation links, reload and mobile")
        print(
            "PASS fixture UI: load error/retry, typing focus, lost response replay, no local mirror, archive/restore, dirty-close, mobile overflow",
            flush=True,
        )
    finally:
        browser.close()
