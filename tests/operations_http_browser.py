"""Real admin/member HTTP flows and explicitly simulated UI failure responses."""

import json
import sys
from pathlib import Path

from browser_lifecycle import close_browser
from playwright.sync_api import expect, sync_playwright

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
output = Path(config["output"])
checks, errors, forbidden, writes = [], [], [], []
with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "request",
        lambda request: (
            writes.append(request.url)
            if request.url.startswith(config["api_origin"])
            and request.method not in {"GET", "OPTIONS"}
            else None
        ),
    )
    page.route(
        "http://127.0.0.1:8000/**",
        lambda route: (forbidden.append(route.request.url), route.abort()),
    )
    page.goto(config["web_origin"] + "/settings/privacy", wait_until="networkidle")
    with page.expect_response(config["api_origin"] + "/v1/admin/access") as access:
        page.get_by_role("complementary", name="工作区侧栏").get_by_label(
            "账户菜单", exact=True
        ).click()
    if config["mode"] == "member":
        assert access.value.status == 200 and access.value.json()["allowed"] is False
        expect(page.get_by_role("link", name="管理员控制台", exact=True)).to_have_count(0)
        # Development HMR traffic is not page readiness. Wait for the actual
        # authorization UI below after the document arrives.
        page.goto(config["web_origin"] + "/admin/operations", wait_until="domcontentloaded")
        expect(page.locator("main").get_by_role("alert")).to_contain_text("当前账号没有管理员权限")
        expect(page.get_by_role("table")).to_have_count(0)
        page.set_viewport_size({"width": 390, "height": 900})
        page.screenshot(path=str(output / "S17-permission-denied-390.png"), full_page=True)
        checks.append("real member capability hides entry and direct API route is denied")
        page.goto(config["web_origin"] + "/admin/operations/audit", wait_until="domcontentloaded")
        expect(page.locator("main").get_by_role("alert")).to_contain_text("当前账号没有管理员权限")
        expect(page.get_by_role("table")).to_have_count(0)
        page.screenshot(path=str(output / "S17-audit-denied-390.png"), full_page=True)
        checks.append("real member audit route denial persists without exposing history")
    elif config["mode"] == "worker-offline":
        page.get_by_role("link", name="管理员控制台", exact=True).click()
        page.wait_for_load_state("networkidle")
        row = page.get_by_role("row").filter(has_text="Agent 任务工作器")
        expect(row).to_contain_text("未检测到工作器")
        expect(page.get_by_role("row").filter(has_text="任务消息服务")).to_contain_text("正常")
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S17-worker-offline-{width}.png"), full_page=True)
        checks.append(
            "real worker process killed and TTL expired; HTTP UI distinguishes offline from Redis failure"
        )
    else:
        page.get_by_role("link", name="管理员控制台", exact=True).click()
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("heading", name="运行管理", exact=True)).to_be_visible()
        expect(page.get_by_role("table")).to_have_count(2)
        expect(page.get_by_role("navigation", name="面试准备")).to_have_count(0)
        expect(page.get_by_role("row").filter(has_text="数据库连接")).to_contain_text("正常")
        expect(page.get_by_role("row").filter(has_text="任务消息服务")).to_contain_text("正常")
        expect(page.get_by_role("row").filter(has_text="Agent 任务工作器")).to_contain_text(
            "检测到工作器"
        )
        assert "PRIVATE" not in page.inner_text("body")
        page.screenshot(path=str(output / "S17-overview-1440.png"), full_page=True)
        page.get_by_role("button", name="查看Agent 任务工作器检查项").click()
        expect(page.get_by_role("dialog")).to_contain_text("每 5 秒刷新一次")
        expect(page.get_by_role("dialog")).to_contain_text("最多 20 秒过期")
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).not_to_be_visible()
        expect(page.get_by_role("button", name="查看Agent 任务工作器检查项")).to_be_focused()
        checks.append("real owner entry, isolated shell, database, Redis and live worker presence")
        nav = page.get_by_role("navigation", name="管理员导航", exact=True)
        for label, path in (
            ("服务与队列", "services"),
            ("采集连接", "connections"),
            ("异常记录", "exceptions"),
            ("访问审计", "audit"),
        ):
            nav.get_by_role("link", name=label, exact=True).click()
            expect(page.get_by_role("heading", name=label, exact=True, level=1)).to_be_visible(
                timeout=30000
            )
            expect(page).to_have_title(label + " | CR 管理员控制台")
            expect(nav.get_by_role("link", name=label, exact=True)).to_have_attribute(
                "aria-current", "page"
            )
            refresh_label = "刷新记录" if path == "audit" else "刷新状态"
            expect(page.get_by_role("button", name=refresh_label, exact=True)).to_be_enabled()
            if path == "services":
                task_counts = (
                    page.locator("section").filter(has_text="任务与投递").locator("dl").nth(1)
                )
                expect(task_counts).to_contain_text("活跃租约")
                expect(task_counts).not_to_contain_text("还没有任务")
                per_status = task_counts.locator("> div:not(:first-child) > dd").all_inner_texts()
                assert sum(int(value) for value in per_status) == 1, per_status
            page.screenshot(path=str(output / f"S17-{path}-1440.png"), full_page=True)
        checks.append(
            "all admin views navigate, retain correct selection and show real workspace-only counts"
        )
        audit_api = config["api_origin"] + "/v1/admin/access-audit*"
        rows = page.locator("table tbody tr")
        expect(rows).to_have_count(25)
        with page.expect_response(audit_api) as first_response:
            page.get_by_role("button", name="刷新记录", exact=True).click()
        first_ids = {item["id"] for item in first_response.value.json()["items"]}
        expect(rows).to_have_count(25)
        with page.expect_response(audit_api) as second_response:
            page.get_by_role("button", name="下一页", exact=True).click()
        assert "cursor=" in second_response.value.url
        second_ids = {item["id"] for item in second_response.value.json()["items"]}
        assert first_ids.isdisjoint(second_ids) and second_ids
        expect(page.get_by_text("第 2 页", exact=False)).to_be_visible()
        page.get_by_role("button", name="上一页", exact=True).click()
        expect(page.get_by_text("第 1 页", exact=False)).to_be_visible()
        with page.expect_response(audit_api) as filtered:
            page.get_by_label("访问结果", exact=False).select_option("denied")
        assert "decision=denied" in filtered.value.url
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("其他访问者")
        expect(rows.first).to_contain_text("拒绝访问")
        with page.expect_response(audit_api) as empty:
            page.get_by_label("访问操作", exact=False).select_option("operations_view")
        assert "action=operations_view" in empty.value.url
        expect(page.get_by_text("没有符合筛选条件的访问记录", exact=True)).to_be_visible()
        page.screenshot(path=str(output / "S17-audit-empty-1440.png"), full_page=True)
        page.get_by_label("访问结果", exact=False).select_option("")
        expect(rows).to_have_count(25)
        page.get_by_label("访问操作", exact=False).select_option("")
        expect(page.get_by_role("button", name="刷新记录", exact=True)).to_be_enabled()
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S17-audit-{width}.png"), full_page=True)
        page.route(audit_api, lambda route: route.fulfill(status=503, body="PRIVATE audit failure"))
        page.get_by_role("button", name="刷新记录", exact=True).click()
        expect(page.locator("main").get_by_role("alert")).to_contain_text("访问记录读取失败")
        expect(page.get_by_role("table")).to_have_count(0)
        assert "PRIVATE" not in page.inner_text("body")
        page.screenshot(path=str(output / "S17-audit-unavailable-390.png"), full_page=True)
        page.unroute(audit_api)
        page.get_by_role("button", name="重新检查", exact=True).click()
        expect(rows).to_have_count(25)
        audit_pending = []
        page.route(audit_api, lambda route: audit_pending.append(route))
        page.get_by_role("button", name="刷新记录", exact=True).click()
        expect(page.get_by_role("button", name="读取中…", exact=True)).to_be_disabled()
        expect(page.get_by_role("table")).to_have_count(0)
        page.screenshot(path=str(output / "S17-audit-loading-390.png"), full_page=True)
        assert len(audit_pending) == 1
        audit_pending.pop().continue_()
        expect(rows).to_have_count(25)
        page.unroute(audit_api)
        checks.append(
            "real audit filters, disjoint cursor pages, empty state and responsive layouts; simulated outage/loading recover"
        )
        page.set_viewport_size({"width": 1440, "height": 1000})
        nav.get_by_role("link", name="运行管理", exact=True).click()
        expect(page.get_by_role("heading", name="运行管理", exact=True, level=1)).to_be_visible()
        expect(page.get_by_role("button", name="刷新状态", exact=True)).to_be_enabled()
        expect(page.get_by_role("table")).to_have_count(2)
        known = (
            page.get_by_role("row")
            .filter(has_text="API 服务")
            .locator("td")
            .nth(1)
            .locator("[data-slot='badge']")
        )
        worker_state = (
            page.get_by_role("row")
            .filter(has_text="Agent 任务工作器")
            .locator("td")
            .nth(1)
            .locator("[data-slot='badge']")
        )
        assert known.evaluate("el => getComputedStyle(el).color") == worker_state.evaluate(
            "el => getComputedStyle(el).color"
        )
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(output / f"S17-overview-{width}.png"), full_page=True)
        page.get_by_label("管理员导航菜单", exact=True).click()
        page.get_by_role("navigation", name="管理员移动导航", exact=True).get_by_role(
            "link", name="服务与队列", exact=True
        ).click()
        expect(page.get_by_role("heading", name="服务与队列", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="刷新状态", exact=True)).to_be_enabled()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(output / "S17-services-390.png"), full_page=True)
        checks.append(
            "1440/768/390 screenshots without viewport overflow and working mobile navigation"
        )
        api = config["api_origin"] + "/v1/admin/operations"

        def unavailable_worker(route):
            route.fulfill(status=200, json=failed_probe_snapshot)

        with page.expect_response(api) as live_snapshot:
            page.get_by_role("button", name="刷新状态", exact=True).click()
        assert live_snapshot.value.status == 200
        failed_probe_snapshot = live_snapshot.value.json()
        failed_probe_snapshot["services"]["worker_heartbeat"] = "unavailable"
        expect(page.get_by_role("button", name="刷新状态", exact=True)).to_be_enabled()
        page.route(api, unavailable_worker)
        page.get_by_role("button", name="刷新状态", exact=True).click()
        expect(page.get_by_role("row").filter(has_text="Agent 任务工作器")).to_contain_text(
            "检查失败"
        )
        expect(page.get_by_role("row").filter(has_text="任务消息服务")).to_contain_text("正常")
        page.screenshot(path=str(output / "S17-worker-check-failed-390.png"), full_page=True)
        page.unroute(api)
        page.get_by_role("button", name="刷新状态", exact=True).click()
        expect(page.get_by_role("row").filter(has_text="Agent 任务工作器")).to_contain_text(
            "检测到工作器"
        )
        checks.append(
            "simulated worker probe failure is distinct from offline and recovers to live presence"
        )
        page.route(
            api,
            lambda route: route.fulfill(
                status=503,
                json={
                    "error": {
                        "code": "OPERATIONS_UNAVAILABLE",
                        "message": "PRIVATE raw service detail",
                    }
                },
            ),
        )
        page.get_by_role("button", name="刷新状态", exact=True).click()
        expect(page.locator("main").get_by_role("alert")).to_contain_text("运行状态读取失败")
        expect(page.get_by_role("table")).to_have_count(0)
        assert "PRIVATE" not in page.inner_text("body")
        page.screenshot(path=str(output / "S17-service-unavailable-390.png"), full_page=True)
        page.unroute(api)
        page.get_by_role("button", name="重新检查", exact=True).click()
        expect(page.get_by_role("button", name="刷新状态", exact=True)).to_be_enabled()
        expect(page.get_by_role("table")).to_have_count(1)
        pending = []
        page.route(api, lambda route: pending.append(route))
        page.get_by_role("button", name="刷新状态", exact=True).click()
        expect(page.get_by_role("button", name="检查中…", exact=True)).to_be_disabled()
        expect(page.get_by_role("table")).to_have_count(0)
        assert len(pending) == 1
        page.screenshot(path=str(output / "S17-checking-390.png"), full_page=True)
        pending.pop().continue_()
        expect(page.get_by_role("button", name="刷新状态", exact=True)).to_be_enabled()
        page.unroute(api)
        checks.append(
            "simulated unavailable response clears old health, hides raw detail and retries to real data"
        )
        assert "PRIVATE" not in page.inner_text("body")
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.goto(config["web_origin"] + "/settings/privacy", wait_until="networkidle")
        access_api = config["api_origin"] + "/v1/admin/access"
        page.route(
            access_api, lambda route: route.fulfill(status=503, body="PRIVATE permission failure")
        )
        page.get_by_role("complementary", name="工作区侧栏").get_by_label(
            "账户菜单", exact=True
        ).click()
        expect(page.get_by_text("暂时无法检查管理权限", exact=True)).to_be_visible()
        expect(page.get_by_role("link", name="管理员控制台", exact=True)).to_have_count(0)
        assert "PRIVATE" not in page.inner_text("body")
        page.unroute(access_api)
        page.get_by_role("button", name="重新检查管理权限", exact=True).click()
        expect(page.get_by_role("link", name="管理员控制台", exact=True)).to_be_visible()
        checks.append(
            "simulated capability outage is announced separately from denied permission and recovers"
        )
    assert not errors, errors
    assert not forbidden, forbidden
    assert not writes, writes
    close_browser(browser)
(output / f"{config['mode']}-result.json").write_text(
    json.dumps(
        {
            "checks": checks,
            "errors": errors,
            "forbidden_production_requests": forbidden,
            "writes": writes,
        },
        ensure_ascii=False,
        indent=2,
    ),
    encoding="utf-8",
)
print(json.dumps({"mode": config["mode"], "checks": checks}, ensure_ascii=False))
