"""Fixture-only saved resources UI regression; no live API or database writes.

Requires an existing Next.js server and Python Playwright with Edge installed.
python tests/saved_resources_browser_acceptance.py --base-url http://127.0.0.1:3100
"""

import argparse
import base64
import copy
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--base-url", default="http://127.0.0.1:3100")
parser.add_argument("--api-url", default="http://127.0.0.1:8000")
parser.add_argument("--output", type=Path, default=Path(".local/saved-resources-browser-qa"))
args = parser.parse_args()
OUT = args.output
OUT.mkdir(parents=True, exist_ok=True)
ID = "00000000-0000-4000-8000-000000000001"
records = [
    {
        "id": ID,
        "revision": 1,
        "title": "检索评估方法说明",
        "url": "https://example.invalid/evaluation",
        "category": "__all__",
        "note": "用于设计项目测试集",
        "tags": ["RAG", "检索评估"],
        "source_id": None,
        "source_version_id": None,
        "file_name": None,
        "file_content_type": None,
        "file_size": None,
        "file_sha256": None,
        "file_deleted_at": None,
        "file_available": False,
        "created_at": "2026-11-16T08:00:00Z",
        "updated_at": "2026-11-16T08:00:00Z",
    },
    {
        "id": "00000000-0000-4000-8000-000000000002",
        "revision": 1,
        "title": "项目排查笔记",
        "url": None,
        "category": "我的笔记",
        "note": "复盘一次接口超时的定位过程",
        "tags": ["任务恢复"],
        "source_id": None,
        "source_version_id": None,
        "file_name": None,
        "file_content_type": None,
        "file_size": None,
        "file_sha256": None,
        "file_deleted_at": None,
        "file_available": False,
        "created_at": "2026-11-16T08:00:00Z",
        "updated_at": "2026-11-16T08:00:00Z",
    },
]
mode = {"write": "ok", "list": "ok"}
calls, errors, failures = [], [], []
put_revisions = []
file_body = b""


def api(route):
    global file_body
    req = route.request
    url = urlsplit(req.url)
    if not url.path.startswith("/v1/saved-resources"):
        route.fulfill(status=503, json={})
        return
    if req.method == "POST" and url.path.endswith("/file-preview"):
        payload = req.post_data_json
        assert not url.query
        body = base64.b64decode(payload["content_base64"])
        route.fulfill(
            json={
                "schema_version": "saved-resource-file-preview-v1",
                "file_name": payload["file_name"],
                "file_size": len(body),
                "file_sha256": hashlib.sha256(body).hexdigest(),
                "preview_text": body.decode("utf-8"),
                "preview_truncated": False,
            }
        )
        return
    if url.path.endswith("/file") and req.method == "PUT":
        payload = req.post_data_json
        assert not url.query
        rid = url.path.split("/")[-2]
        body = base64.b64decode(payload["content_base64"])
        assert hashlib.sha256(body).hexdigest() == payload["expected_sha256"]
        file_body = body
        record = {
            "id": rid,
            "revision": payload["expected_revision"] + 1,
            "title": payload["title"],
            "url": None,
            "category": payload["category"],
            "note": payload["note"],
            "tags": payload["tags"],
            "source_id": None,
            "source_version_id": None,
            "file_name": payload["file_name"],
            "file_content_type": "text/markdown",
            "file_size": len(body),
            "file_sha256": hashlib.sha256(body).hexdigest(),
            "file_deleted_at": None,
            "file_available": True,
            "created_at": "2026-11-16T08:00:00Z",
            "updated_at": "2026-11-16T08:30:00Z",
        }
        records[:] = [row for row in records if row["id"] != rid]
        records.insert(0, record)
        route.fulfill(json=record)
        return
    if url.path.endswith("/file") and req.method == "GET":
        calls.append(("GET-file", req.url))
        rid = url.path.split("/")[-2]
        current = next((r for r in records if r["id"] == rid), None)
        if not current or not current["file_available"]:
            route.fulfill(status=404, json={})
        else:
            route.fulfill(
                status=200,
                body=file_body,
                headers={
                    "Content-Disposition": "attachment; filename*=UTF-8''"
                    + quote(current["file_name"], safe=""),
                    "X-File-SHA256": current["file_sha256"],
                    "Access-Control-Expose-Headers": "Content-Disposition, X-File-SHA256",
                },
            )
        return
    if url.path.endswith("/file") and req.method == "DELETE":
        rid = url.path.split("/")[-2]
        current = next((r for r in records if r["id"] == rid), None)
        current.update(
            revision=current["revision"] + 1,
            file_available=False,
            file_deleted_at="2026-11-16T09:00:00Z",
        )
        file_body = b""
        route.fulfill(status=204)
        return
    if req.method == "GET" and url.path.startswith("/v1/saved-resources/"):
        rid = url.path.rsplit("/", 1)[-1]
        current = next((r for r in records if r["id"] == rid), None)
        route.fulfill(status=200, json=current) if current else route.fulfill(status=404, json={})
        return
    if req.method == "GET":
        if mode["list"] == "fail":
            route.fulfill(status=503, json={})
            return
        p = parse_qs(url.query, keep_blank_values=True)
        rows = copy.deepcopy(records)
        q = p.get("q", [""])[0]
        if q:
            rows = [
                r
                for r in rows
                if q.lower()
                in (r["title"] + r["note"] + (r["url"] or "") + " ".join(r["tags"])).lower()
            ]
        if "category" in p:
            rows = [r for r in rows if r["category"] == p["category"][0]]
        if "tag" in p:
            rows = [r for r in rows if p["tag"][0] in r["tags"]]
        kind = p.get("kind", [""])[0]
        if kind:
            rows = [
                r
                for r in rows
                if (
                    bool(r["url"])
                    if kind == "link"
                    else r["file_name"] is not None
                    if kind == "file"
                    else r["url"] is None and r["file_name"] is None
                )
            ]
        sort = p.get("sort", ["updated_desc"])[0]
        if sort in {"title_asc", "title_desc"}:
            rows.sort(key=lambda row: row["title"], reverse=sort == "title_desc")
        cats = sorted(set(r["category"] for r in records))
        route.fulfill(
            json={
                "items": rows,
                "total": len(rows),
                "limit": 25,
                "offset": 0,
                "categories": [
                    {"name": c, "count": sum(r["category"] == c for r in records)} for c in cats
                ],
            }
        )
        return
    calls.append((req.method, req.url))
    if mode["write"] == "fail":
        route.fulfill(status=503, json={})
        return
    rid = url.path.rsplit("/", 1)[-1]
    if req.method == "PUT":
        data = req.post_data_json
        put_revisions.append(data["expected_revision"])
        current = next((r for r in records if r["id"] == rid), None)
        if mode["write"] == "conflict":
            mode["write"] = "ok"
            current["revision"] += 1
            current["title"] = "另一处更新的标题"
            current["note"] = "另一处保存的最新备注"
            route.fulfill(status=409, json={"error": {"code": "SAVED_RESOURCE_REVISION_CONFLICT"}})
            return
        row = {k: v for k, v in data.items() if k != "expected_revision"}
        row.update(
            id=rid,
            revision=data["expected_revision"] + 1,
            created_at="2026-11-16T08:00:00Z",
            updated_at="2026-11-16T08:30:00Z",
        )
        row.update(
            {
                key: current[key] if current else value
                for key, value in {
                    "file_name": None,
                    "file_content_type": None,
                    "file_size": None,
                    "file_sha256": None,
                    "file_deleted_at": None,
                    "file_available": False,
                }.items()
            }
        )
        if current:
            records.remove(current)
        records.insert(0, row)
        route.fulfill(json=row)
        return
    if req.method == "DELETE":
        current = next(row for row in records if row["id"] == rid)
        assert parse_qs(url.query)["revision"] == [str(current["revision"])]
        if mode.get("batch_conflict_id") == rid:
            route.fulfill(status=409, json={"error": {"code": "SAVED_RESOURCE_REVISION_CONFLICT"}})
            return
        records[:] = [r for r in records if r["id"] != rid]
        route.fulfill(status=204)
        return
    route.fulfill(status=404, json={})


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    try:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(15000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        page.route("https://fonts.gstatic.com/**", lambda route: route.abort())
        page.route(args.api_url.rstrip("/") + "/**", api)
        page.goto(args.base_url.rstrip("/") + "/sources/saved")
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("heading", name="我的收藏", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="检索评估方法说明", exact=True)).to_be_visible()
        expect(
            page.get_by_role("navigation", name="主导航").get_by_role(
                "link", name="学习资料", exact=True
            )
        ).to_have_attribute("aria-current", "page")
        page.screenshot(path=str(OUT / "desktop-list.png"), full_page=True)
        titles = page.locator(".saved-table .saved-title")
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            sort = page.get_by_label("排序方式", exact=True)
            sort.select_option("title_desc")
            expect(titles).to_have_text(["项目排查笔记", "检索评估方法说明"])
            sort.select_option("title_asc")
            expect(titles).to_have_text(["检索评估方法说明", "项目排查笔记"])
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            sort.select_option("updated_desc")
        page.set_viewport_size({"width": 1440, "height": 1000})
        # A real category may have the same name as a former select sentinel.
        page.get_by_label("资料分类", exact=True).select_option(label="__all__")
        expect(page.get_by_role("button", name="项目排查笔记", exact=True)).to_have_count(0)
        expect(page.get_by_role("button", name="检索评估方法说明", exact=True)).to_be_visible()
        page.get_by_label("资料分类", exact=True).select_option(label="全部分类")
        expect(page.get_by_role("button", name="项目排查笔记", exact=True)).to_be_visible()
        page.get_by_label("按标签筛选", exact=True).fill("任务恢复")
        expect(page.get_by_role("button", name="项目排查笔记", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="检索评估方法说明", exact=True)).to_have_count(0)
        page.get_by_label("按标签筛选", exact=True).fill("面试")
        expect(page.get_by_text("没有找到匹配的资料", exact=True)).to_be_visible()
        page.get_by_role("button", name="清除筛选", exact=True).click()
        expect(page.get_by_role("button", name="检索评估方法说明", exact=True)).to_be_visible()
        desktop_trigger = page.get_by_role("button", name="移除收藏：检索评估方法说明", exact=True)
        desktop_trigger.click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_role("button", name="取消", exact=True)).to_be_focused()
        box = dialog.bounding_box()
        assert box and 0 <= box["y"] and box["y"] + box["height"] <= 1000
        page.screenshot(path=str(OUT / "desktop-remove.png"), full_page=True)
        dialog.get_by_role("button", name="取消", exact=True).click()
        expect(dialog).to_have_count(0)
        expect(desktop_trigger).to_be_focused()
        page.get_by_label("搜索收藏的资料", exact=True).fill("排查")
        expect(page.get_by_role("button", name="检索评估方法说明", exact=True)).to_have_count(0)
        expect(page.get_by_role("button", name="项目排查笔记", exact=True)).to_be_visible()
        page.get_by_label("搜索收藏的资料", exact=True).fill("没有这份资料")
        expect(page.get_by_text("没有找到匹配的资料", exact=True)).to_be_visible()
        page.get_by_role("button", name="清除筛选", exact=True).click()
        page.get_by_role("button", name="添加资料", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        dialog.get_by_label("资料标题", exact=True).fill("QA 链接")
        dialog.get_by_label("资料链接", exact=True).fill("https://example.invalid/qa")
        dialog.get_by_label("分类（选填）", exact=True).fill("任务恢复")
        dialog.get_by_label("备注（选填）", exact=True).fill("保留输入检查")
        mode["write"] = "fail"
        dialog.get_by_role("button", name="保存资料", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("输入已保留")
        expect(dialog.get_by_label("资料标题", exact=True)).to_have_value("QA 链接")
        page.screenshot(path=str(OUT / "desktop-save-error.png"), full_page=True)
        mode["write"] = "ok"
        dialog.get_by_role("button", name="保存资料", exact=True).click()
        expect(dialog).to_have_count(0)
        expect(page.get_by_role("button", name="QA 链接", exact=True)).to_be_visible()
        page.reload()
        page.wait_for_load_state("networkidle")
        expect(page.get_by_role("button", name="QA 链接", exact=True)).to_be_visible()
        page.get_by_role("button", name="查看与编辑：QA 链接", exact=True).click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("资料标题", exact=True).fill("不应覆盖")
        dialog.get_by_label("备注（选填）", exact=True).fill("本地草稿必须保留")
        mode["write"] = "conflict"
        dialog.get_by_role("button", name="保存资料", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("已在其他位置更新")
        expect(dialog.get_by_role("button", name="保存资料", exact=True)).to_be_disabled()
        expect(dialog.get_by_label("资料标题", exact=True)).to_have_value("不应覆盖")
        expect(dialog.get_by_label("备注（选填）", exact=True)).to_have_value("本地草稿必须保留")
        expect(dialog.get_by_text("另一处更新的标题", exact=False)).to_be_visible()
        expect(dialog.get_by_text("另一处保存的最新备注", exact=False)).to_be_visible()
        assert put_revisions == [0, 1], put_revisions
        dialog.get_by_role("button", name="保留我的草稿并继续编辑", exact=True).click()
        expect(dialog.get_by_label("资料标题", exact=True)).to_have_value("不应覆盖")
        expect(dialog.get_by_label("备注（选填）", exact=True)).to_have_value("本地草稿必须保留")
        assert len(put_revisions) == 2, "rebasing a draft must never save it automatically"
        dialog.get_by_role("button", name="保存资料", exact=True).click()
        expect(dialog).to_have_count(0)
        assert put_revisions[-1] == 2
        expect(page.get_by_role("button", name="不应覆盖", exact=True)).to_be_visible()
        page.get_by_role("button", name="查看与编辑：不应覆盖", exact=True).click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("资料标题", exact=True).fill("本地输入待替换")
        mode["write"] = "conflict"
        dialog.get_by_role("button", name="保存资料", exact=True).click()
        expect(dialog.get_by_text("另一处更新的标题", exact=False)).to_be_visible()
        page.once("dialog", lambda d: d.accept())
        dialog.get_by_role("button", name="载入最新内容", exact=True).click()
        expect(dialog.get_by_label("资料标题", exact=True)).to_have_value("另一处更新的标题")
        expect(dialog.get_by_label("备注（选填）", exact=True)).to_have_value(
            "另一处保存的最新备注"
        )
        assert len(put_revisions) == 4, "loading latest content must not save automatically"
        dialog.get_by_role("button", name="取消", exact=True).click()
        page.screenshot(path=str(OUT / "desktop-conflict.png"), full_page=True)
        mode["write"] = "ok"
        page.get_by_role("button", name="写笔记", exact=True).click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("资料标题", exact=True).fill("QA 笔记")
        dialog.get_by_label("笔记内容", exact=True).fill("<script>这是一段纯文本</script>")
        dialog.get_by_role("button", name="保存资料", exact=True).click()
        expect(dialog).to_have_count(0)
        expect(page.get_by_role("button", name="QA 笔记", exact=True)).to_be_visible()
        page.get_by_role("button", name="上传文件", exact=True).click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("资料标题", exact=True).fill("离线面试指南")
        dialog.get_by_label("选择 PDF、TXT 或 Markdown 文件", exact=True).set_input_files(
            {
                "name": "面试说明.md",
                "mimeType": "text/markdown",
                "buffer": "# 面试说明\n\n用真实项目案例回答技术问题。".encode("utf-8"),
            }
        )
        dialog.get_by_role("button", name="预览文件", exact=True).click()
        expect(dialog.get_by_role("region", name="文件内容预览")).to_contain_text("真实项目案例")
        dialog.get_by_role("button", name="保存文件", exact=True).click()
        expect(dialog).to_have_count(0)
        file_row = page.get_by_role("button", name="查看与编辑：离线面试指南", exact=True)
        expect(file_row).to_be_visible()
        page.get_by_role("button", name="批量管理", exact=True).click()
        expect(page.get_by_role("checkbox", name="选择收藏：离线面试指南")).to_be_disabled()
        page.get_by_role("button", name="退出批量管理", exact=True).click()
        page.get_by_label("资料类型", exact=True).select_option(label="文件")
        expect(file_row).to_be_visible()
        page.get_by_label("资料类型", exact=True).select_option(label="全部类型")
        with page.expect_download() as downloaded:
            page.get_by_role("button", name="下载文件：离线面试指南", exact=True).click()
        assert downloaded.value.suggested_filename == "面试说明.md"
        assert Path(downloaded.value.path()).read_bytes() == file_body
        expect(page.get_by_role("status")).to_contain_text("通过 SHA-256 校验并开始下载")
        assert any(call[0] == "GET-file" for call in calls)
        page.get_by_role("button", name="删除文件：离线面试指南", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("收藏条目、标题、备注和历史引用会保留")
        dialog.get_by_role("button", name="删除附件", exact=True).click()
        expect(dialog).to_have_count(0)
        expect(
            page.get_by_role("button", name="重新上传文件：离线面试指南", exact=True)
        ).to_be_visible()
        for width in (1440, 900, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            page.screenshot(path=str(OUT / f"list-{width}.png"), full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                f"overflow {width}"
            )
            if width <= 900:
                for row in page.locator(".saved-table tbody tr").all():
                    first, second = row.locator("td").nth(0), row.locator("td").nth(1)
                    metadata = first.locator(".row-sub").last.bounding_box()
                    following = second.bounding_box()
                    assert (
                        metadata
                        and following
                        and metadata["y"] + metadata["height"] <= following["y"]
                    ), f"saved resource metadata must follow the title at {width}px"
        page.get_by_role("button", name="移除收藏：QA 笔记", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("历史成果中的引用会保留")
        box = dialog.bounding_box()
        assert box and 0 <= box["y"] and box["y"] + box["height"] <= 1000
        expect(dialog.get_by_role("button", name="取消", exact=True)).to_be_focused()
        page.keyboard.press("Shift+Tab")
        expect(dialog.get_by_role("button", name="移除收藏", exact=True)).to_be_focused()
        page.keyboard.press("Tab")
        expect(dialog.get_by_role("button", name="取消", exact=True)).to_be_focused()
        page.screenshot(path=str(OUT / "mobile-remove.png"), full_page=True)
        dialog.get_by_role("button", name="取消", exact=True).click()
        assert any(r["title"] == "QA 笔记" for r in records)
        page.get_by_role("button", name="移除收藏：QA 笔记", exact=True).click()
        page.get_by_role("dialog").get_by_role("button", name="移除收藏", exact=True).click()
        expect(page.get_by_role("button", name="QA 笔记", exact=True)).to_have_count(0)
        mode["list"] = "fail"
        page.get_by_label("搜索收藏的资料", exact=True).fill("无法读取")
        expect(page.get_by_role("alert").filter(has_text="收藏暂时无法更新")).to_contain_text(
            "暂时无法读取收藏"
        )
        page.screenshot(path=str(OUT / "mobile-list-error.png"), full_page=True)
        mode["list"] = "ok"
        page.get_by_role("button", name="重新读取", exact=True).click()
        expect(page.get_by_text("没有找到匹配的资料", exact=True)).to_be_visible()
        page.get_by_role("button", name="清除筛选", exact=True).click()
        conflict_row = next(row for row in records if row["id"] == ID)
        removed_row = next(row for row in records if row["title"] == "项目排查笔记")
        page.get_by_role("button", name="批量管理", exact=True).click()
        for row in (conflict_row, removed_row):
            page.get_by_role("checkbox", name="选择收藏：" + row["title"], exact=True).check()
        page.get_by_role("button", name="移除所选收藏", exact=True).click()
        dialog = page.get_by_role("dialog", name="移除所选的 2 项收藏？")
        expect(dialog).to_contain_text(conflict_row["title"])
        expect(dialog).to_contain_text(removed_row["title"])
        page.screenshot(path=str(OUT / "mobile-batch-confirm.png"), full_page=True)
        before = len(calls)
        dialog.get_by_role("button", name="取消", exact=True).click()
        assert len(calls) == before
        page.get_by_role("button", name="移除所选收藏", exact=True).click()
        mode["batch_conflict_id"] = conflict_row["id"]
        dialog.get_by_role("button", name="移除收藏", exact=True).click()
        expect(dialog).to_have_count(0)
        expect(page.get_by_role("status")).to_contain_text("已移除 1 项，1 项未确认移除")
        expect(page.get_by_role("button", name=removed_row["title"], exact=True)).to_have_count(0)
        expect(page.get_by_role("button", name=conflict_row["title"], exact=True)).to_be_visible()
        assert sorted(
            urlsplit(url).path.rsplit("/", 1)[-1]
            for method, url in calls[before:]
            if method == "DELETE"
        ) == sorted((conflict_row["id"], removed_row["id"]))
        assert errors == [], errors
        (OUT / "result.json").write_text(
            json.dumps(
                {
                    "pageerrors": errors,
                    "calls": calls,
                    "widths": [1440, 900, 390],
                    "mode": "explicit in-memory API fixtures; not full-stack E2E",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("saved_resources_browser_qa_pass", len(calls), "mutation_requests")
    finally:
        browser.close()
