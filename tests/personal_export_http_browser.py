"""One real private HTTP download, plus explicitly simulated UI failure states."""

import json
import sys
from pathlib import Path

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
checks, errors, forbidden, downloads, pending = [], [], [], [], []
deletions, deletion_requests = [], []
deletion_mode = "blocked"
mode = "held"

with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("download", lambda d: downloads.append(d.suggested_filename))
    page.route("http://127.0.0.1:8000/**", lambda r: (forbidden.append(r.request.url), r.abort()))
    page.add_init_script("""(() => {
      window.exportUrls = {created:0, revoked:0};
      const create = URL.createObjectURL.bind(URL), revoke = URL.revokeObjectURL.bind(URL);
      URL.createObjectURL = (...args) => { window.exportUrls.created++; return create(...args); };
      URL.revokeObjectURL = (...args) => { window.exportUrls.revoked++; return revoke(...args); };
    })();""")

    def route_export(route):
        if mode == "held":
            pending.append(route)
        elif mode == "real":
            route.continue_()
        else:
            # Test-only UI fixtures; successful downloads above/below use real HTTP/DB.
            status, code = (
                (429, "PERSONAL_EXPORT_BUSY")
                if mode == "busy"
                else (503, "PERSONAL_EXPORT_TIMEOUT")
            )
            body = {"error": {"code": code, "message": "private raw detail"}}
            if mode == "invalid":
                status, body = 200, {"schema_version": "cr-personal-export-v1"}
            route.fulfill(
                status=status,
                content_type="application/json",
                body=json.dumps(body),
                headers={
                    "Access-Control-Allow-Origin": config["web_origin"],
                    "Cache-Control": "private, no-store",
                },
            )

    page.route(config["api_origin"] + "/v1/privacy/export", route_export)

    def route_deletion(route):
        if route.request.method != "POST":
            route.continue_()
            return
        deletion_requests.append(route.request.post_data_json)
        if deletion_mode == "blocked":
            route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps(
                    {"error": {"code": "TASKS_MUST_STOP", "message": "private detail"}}
                ),
                headers={"Access-Control-Allow-Origin": config["web_origin"]},
            )
        elif deletion_mode == "held":
            deletions.append(route)
        else:
            route.continue_()

    page.route(config["api_origin"] + "/v1/privacy/deletion", route_deletion)
    try:
        page.goto(config["web_origin"] + "/settings/privacy")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("heading", name="设置", exact=True, level=1)).to_be_visible()
        expect(
            page.get_by_role("navigation", name="设置分类").get_by_role("link", name="数据与隐私")
        ).to_have_attribute("aria-current", "page")
        expect(page.get_by_role("button", name="查看删除范围")).to_be_enabled()
        before_storage = page.evaluate("({local:{...localStorage},session:{...sessionStorage}})")
        export_region = page.get_by_role("region", name="导出个人数据", exact=True)
        button = export_region.get_by_role("button", name="开始导出", exact=True)
        button.click()
        expect(page.get_by_role("button", name="正在生成…", exact=True)).to_be_disabled()
        assert len(pending) == 1 and not downloads
        page.get_by_role("button", name="正在生成…").evaluate("el => {el.click();el.click()}")
        assert len(pending) == 1
        page.screenshot(path=str(output / "S16-export-loading-1440.png"), full_page=True)
        with (
            page.expect_download() as downloaded,
            page.expect_response(config["api_origin"] + "/v1/privacy/export") as response,
        ):
            pending.pop().continue_()
        assert response.value.status == 200
        assert response.value.headers["cache-control"] == "private, no-store"
        assert response.value.headers["x-content-type-options"] == "nosniff"
        download = downloaded.value
        assert download.suggested_filename == "cr-personal-data.json" and download.failure() is None
        destination = output / "download.json"
        download.save_as(destination)
        content = destination.read_text(encoding="utf-8")
        data = json.loads(content)
        assert data["actor_id"] == config["actor_id"]
        assert (
            data["sections"]["profile_versions"][0]["content"]["basics"]["summary"]
            == "浏览器合成个人背景"
        )
        assert "禁止导出" not in content
        expect(page.get_by_role("status").filter(has_text="已向浏览器发送下载")).to_be_visible()
        # reason=object URL cleanup; dependency=download handoff; timeout=3s;
        # poll=browser predicate; critical_path=true; fallback=fail and retain evidence.
        page.wait_for_function(
            "window.exportUrls.created === 1 && window.exportUrls.revoked === 1", timeout=3000
        )
        checks.append(
            "real HTTP/PostgreSQL download, owner isolation, no-store and object URL cleanup"
        )
        checks.append("busy state prevents repeated submission")
        with page.expect_response(config["api_origin"] + "/v1/privacy/deletion/preview") as checked:
            page.get_by_role("button", name="查看删除范围").click()
        assert checked.value.status == 200
        assert checked.value.headers["cache-control"] == "private, no-store"
        preview = checked.value.json()
        assert preview["counts"]["profile_versions"] == 1
        assert preview["blockers"] == []
        expect(page.get_by_role("heading", name="当前数据范围")).to_be_visible()
        expect(page.locator("#deletion-preview")).to_contain_text("1 个简历经历版本")
        expect(page.locator("#deletion-preview")).to_contain_text("查询完成，未提交删除申请")
        expect(page.locator("#deletion-preview")).to_contain_text("共享资料原文件与索引")
        checks.append("real owner-scoped deletion preview, honest exclusions and no deletion claim")
        first = export_region.bounding_box()
        second = page.get_by_role("region", name="你的资料如何使用", exact=True).bounding_box()
        assert first and second and second["y"] - first["y"] - first["height"] >= 19
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S16-export-success-{width}.png"), full_page=True)
        checks.append("1440/768/390 responsive visual capture without horizontal overflow")
        for mode, message in (
            ("busy", "已有导出正在生成"),
            ("timeout", "生成导出文件超时"),
            ("invalid", "导出文件校验未通过"),
        ):
            count = len(downloads)
            export_region.get_by_role(
                "button", name="开始导出" if mode == "busy" else "重试导出", exact=True
            ).click()
            expect(export_region.get_by_role("alert")).to_contain_text(message)
            assert "private raw detail" not in page.inner_text("body") and len(downloads) == count
            page.screenshot(path=str(output / f"S16-export-{mode}-390.png"), full_page=True)
        checks.append(
            "simulated busy/timeout/malformed files never trigger downloads and allow retry"
        )
        mode = "real"
        with page.expect_download() as retry:
            page.get_by_role("button", name="重试导出", exact=True).click()
        assert retry.value.failure() is None
        assert len(downloads) == 2
        page.wait_for_function(
            "window.exportUrls.created === 2 && window.exportUrls.revoked === 2", timeout=3000
        )
        assert (
            page.evaluate("({local:{...localStorage},session:{...sessionStorage}})")
            == before_storage
        )
        checks.append("real retry succeeds without writing personal JSON to browser storage")

        # Confirmation uses actual preview; only this first changed-state rejection is simulated.
        trigger = page.get_by_role("button", name="确认删除个人数据", exact=True)
        trigger.click()
        dialog = page.get_by_role("dialog", name="确认删除本工作区个人数据？")
        destructive = dialog.get_by_role("button", name="永久删除个人数据", exact=True)
        expect(destructive).to_be_disabled()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S16-delete-confirm-{width}.png"), full_page=True)
        page.keyboard.press("Escape")
        expect(dialog).not_to_be_visible()
        expect(trigger).to_be_focused()
        assert not deletion_requests
        trigger.click()
        dialog.get_by_role("checkbox", name="我已了解删除范围及不可恢复后果").check()
        expect(destructive).to_be_enabled()
        destructive.click()
        deletion = page.get_by_role("region", name="删除服务端个人数据", exact=True)
        expect(deletion.get_by_role("alert")).to_contain_text("先结束任务")
        expect(deletion).not_to_contain_text("个人数据已删除")
        expect(page.get_by_role("button", name="查看删除范围", exact=True)).to_be_disabled()
        assert len(deletion_requests) == 1 and set(deletion_requests[0]) == {
            "request_id",
            "scope_binding",
        }
        assert deletion_requests[0]["scope_binding"] == preview["scope_binding"]
        request_id = deletion_requests[0]["request_id"]
        checks.append("acknowledgement, Escape focus return and simulated changed-state blocker")

        deletion_mode = "held"
        page.evaluate(
            """api => {
            const original = window.fetch.bind(window);
            window.fetch = async (...args) => {
                const response = await original(...args);
                if (String(args[0]) === api + '/v1/privacy/deletion' && response.ok) {
                    window.actualDeletionReceipt = await response.clone().json();
                    return new Response('{}', {status: response.status, headers: response.headers});
                }
                return response;
            };
        }""",
            config["api_origin"],
        )
        page.get_by_role("button", name="使用原请求重试", exact=True).click()
        expect(deletion.get_by_role("status")).to_contain_text("正在删除并核对结果")
        expect(deletion.locator("div[tabindex='-1']")).to_be_focused()
        assert len(deletions) == 1 and len(deletion_requests) == 2
        assert deletion_requests[1] == deletion_requests[0]
        assert page.evaluate(
            "JSON.parse(sessionStorage.getItem('cr-personal-deletion-pending-v2'))"
        ) == {"requestId": request_id, "scopeBinding": preview["scope_binding"]}
        expect(page.get_by_role("button", name="使用原请求重试", exact=True)).not_to_be_visible()
        page.screenshot(path=str(output / "S16-delete-loading-390.png"), full_page=True)
        # Real deletion commits, but the response is deliberately corrupted in transit.
        route = deletions.pop()
        with page.expect_response(config["api_origin"] + "/v1/privacy/deletion") as real_deletion:
            route.continue_()
        actual = real_deletion.value
        assert actual.status == 200, (actual.status, actual.text())
        assert actual.headers["cache-control"] == "private, no-store"
        assert actual.headers["x-content-type-options"] == "nosniff"
        expect(deletion.get_by_role("alert")).to_contain_text("无法确认删除结果")
        completed = page.evaluate("window.actualDeletionReceipt")
        assert completed["state"] == "completed" and completed["request_id"] == request_id
        expect(deletion).not_to_contain_text("个人数据已删除")
        page.screenshot(path=str(output / "S16-delete-uncertain-390.png"), full_page=True)
        page.reload()
        expect(page.get_by_role("button", name="使用原请求重试", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="查看删除范围", exact=True)).to_be_disabled()
        assert len(deletion_requests) == 2  # Reload never submits a mutation automatically.
        deletion_mode = "real"
        with page.expect_response(config["api_origin"] + "/v1/privacy/deletion") as replay:
            page.get_by_role("button", name="使用原请求重试", exact=True).evaluate(
                "el => {el.click();el.click()}"
            )
        assert replay.value.status == 200 and replay.value.json() == completed
        assert len(deletion_requests) == 3 and all(
            item == deletion_requests[0] for item in deletion_requests
        )
        expect(deletion.get_by_role("status")).to_contain_text("个人数据已删除")
        expect(deletion.get_by_role("status")).to_contain_text(request_id)
        assert page.evaluate("sessionStorage.getItem('cr-personal-deletion-pending-v2')") is None
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S16-delete-completed-{width}.png"), full_page=True)
        with page.expect_response(config["api_origin"] + "/v1/privacy/deletion/preview") as empty:
            page.get_by_role("button", name="查看删除范围", exact=True).click()
        assert empty.value.json()["counts"]["profile_versions"] == 0
        expect(deletion.get_by_role("status").filter(has_text="个人数据已删除")).to_contain_text(
            request_id
        )
        checks.append(
            "real committed deletion, lost response, reload and same-request idempotent receipt"
        )
        checks.append(
            "double-click suppressed, private response headers, cleared receipt marker and empty preview"
        )
        assert not errors and not forbidden, (errors, forbidden)
        (output / "browser-result.json").write_text(
            json.dumps(
                {
                    "checks": checks,
                    "downloads": downloads,
                    "errors": errors,
                    "forbidden": forbidden,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("PASS " + json.dumps(checks, ensure_ascii=False))
    finally:
        close_browser(browser)
