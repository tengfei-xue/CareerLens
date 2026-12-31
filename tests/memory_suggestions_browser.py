"""S15 browser verification against a running Web preview; no real API writes."""

import argparse
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--base-url", required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)

candidate = {
    "id": "00000000-0000-5000-8000-000000000012",
    "source": "profile_project",
    "statement": "项目经历：任务恢复。验证过检查点恢复",
}
skip_candidate = {
    "id": "00000000-0000-5000-8000-000000000013",
    "source": "profile_learning",
    "statement": "学习经历：数据库。练习事务隔离",
}
task_candidates = [
    {
        "id": f"00000000-0000-5000-8000-00000000001{number}",
        "task_id": "00000000-0000-4000-8000-000000000019",
        "source": "task_answer",
        "statement": statement,
    }
    for number, statement in [(4, "写过数据库迁移脚本"), (5, "做过接口自动化测试")]
]
stamp = "2026-11-24T04:00:00Z"
saved = {
    "id": candidate["id"],
    "statement": candidate["statement"],
    "revision": 1,
    "status": "active",
    "provenance_kind": "user_entered",
    "evidence_status": "self_reported",
    "excerpt": None,
    "expires_at": None,
    "created_at": stamp,
    "updated_at": stamp,
    "confirmed_at": stamp,
}
facts, writes, errors, unexpected = [], [], [], []
state = {"revision": 1, "unavailable": True, "dismissal_fails": True, "dismissed": False}
reuse = {"enabled": False, "revision": 0}
reuse_writes = []
task_reads, task_reviews = [], []


def api(route):
    request = route.request
    path = urlsplit(request.url).path
    if (request.method, path) == ("GET", "/v1/memory/facts"):
        route.fulfill(json={"facts": facts, "page": 0})
    elif (request.method, path) == ("GET", "/v1/memory/reuse"):
        route.fulfill(json=reuse)
    elif (request.method, path) == ("PUT", "/v1/memory/reuse"):
        body = request.post_data_json
        reuse_writes.append(body)
        if body["expected_revision"] != reuse["revision"]:
            route.fulfill(status=409, json={})
        else:
            reuse.update(enabled=body["enabled"], revision=reuse["revision"] + 1)
            route.fulfill(json=reuse)
    elif (request.method, path) == ("GET", "/v1/memory/suggestions"):
        query = urlsplit(request.url).query
        if query:
            assert query == "include_task_answers=true"
            task_reads.append(query)
        if state["revision"] == 0:
            route.fulfill(
                json={
                    "profile_revision": 0,
                    "suggestions": [
                        item
                        for item in task_candidates
                        if query and not any(review[0] == item["id"] for review in task_reviews)
                    ],
                }
            )
        elif state["unavailable"]:
            route.fulfill(status=503, json={})
        else:
            route.fulfill(
                json={
                    "profile_revision": state["revision"],
                    "suggestions": ([] if facts else [candidate])
                    + ([] if state["dismissed"] else [skip_candidate]),
                }
            )
    elif (request.method, path) == ("POST", f"/v1/memory/suggestions/{candidate['id']}/acceptance"):
        body = request.post_data_json
        writes.append(body)
        if body != {"profile_revision": state["revision"]}:
            route.fulfill(status=409, json={"error": {"code": "MEMORY_SUGGESTION_STALE"}})
        else:
            facts[:] = [saved]
            route.fulfill(status=201, json=saved)
    elif (request.method, path) == (
        "POST",
        f"/v1/memory/suggestions/{skip_candidate['id']}/dismissal",
    ):
        body = request.post_data_json
        writes.append(body)
        assert body == {"profile_revision": state["revision"]}
        if state["dismissal_fails"]:
            route.fulfill(status=503, json={})
        else:
            state["dismissed"] = True
            route.fulfill(status=204)
    elif (
        request.method == "POST"
        and path.startswith("/v1/memory/suggestions/")
        and state["revision"] == 0
    ):
        item_id, action = path.rsplit("/", 2)[-2:]
        item = next(item for item in task_candidates if item["id"] == item_id)
        assert request.post_data_json == {"profile_revision": 0}
        task_reviews.append((item_id, action))
        if action == "acceptance":
            fact = {**saved, "id": item_id, "statement": item["statement"]}
            facts.insert(0, fact)
            route.fulfill(status=201, json=fact)
        else:
            assert action == "dismissal"
            route.fulfill(status=204)
    else:
        unexpected.append((request.method, path))
        route.fulfill(status=503, json={})


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("http://127.0.0.1:8000/**", api)
    page.goto(args.base_url.rstrip("/") + "/memory")
    expect(page.get_by_text("暂时无法读取建议")).to_be_visible()
    expect(page.get_by_role("heading", name="用户已确认的记忆")).to_be_visible()
    state["unavailable"] = False
    page.get_by_role("button", name="重新读取", exact=True).click()
    expect(page.get_by_text("个人背景 · 项目经历")).to_be_visible()
    toggle = page.get_by_role("switch", name="复用已确认的记忆")
    expect(toggle).to_have_attribute("aria-checked", "false")
    for width in (1440, 390):
        page.set_viewport_size({"width": width, "height": 1000})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(args.output / f"S15-pending-{width}.png"), full_page=True)
    assert not writes
    assert not reuse_writes

    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "true")
    page.reload()
    expect(toggle).to_have_attribute("aria-checked", "true")
    reuse["revision"] += 1  # Another tab changed an unrelated preference.
    toggle.click()
    expect(page.get_by_text("未能确认设置已保存，请核对当前状态后重试。")).to_be_visible()
    expect(toggle).to_have_attribute("aria-checked", "true")
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "false")
    assert reuse_writes == [
        {"enabled": True, "expected_revision": 0},
        {"enabled": False, "expected_revision": 1},
        {"enabled": False, "expected_revision": 2},
    ]

    skip_text = page.get_by_text(skip_candidate["statement"], exact=True)
    skip = page.get_by_role("listitem").filter(has=skip_text).get_by_role("button", name="暂不采纳")
    skip.click()
    expect(page.get_by_text("操作没有完成")).to_be_visible()
    expect(skip_text).to_be_visible()
    state["dismissal_fails"] = False
    skip.click()
    expect(page.get_by_text("已跳过这条建议。")).to_be_visible()
    expect(skip_text).to_have_count(0)
    page.reload()
    expect(page.get_by_text(candidate["statement"], exact=True)).to_be_visible()
    expect(skip_text).to_have_count(0)
    assert not facts and writes == [{"profile_revision": 1}] * 2
    writes.clear()

    state["revision"] = 2
    accept = page.get_by_role("button", name="确认并保存", exact=True)
    accept.click()
    expect(page.get_by_text("建议已变化或已被处理。", exact=False)).to_be_visible()
    expect(page.get_by_text("个人背景 · 项目经历")).to_be_visible()
    assert not facts and writes == [{"profile_revision": 1}]
    accept.click()
    expect(page.get_by_text("已加入用户确认的记忆。")).to_be_visible()
    expect(page.get_by_text("没有待审核的建议。")).to_be_visible()
    page.reload()
    expect(page.get_by_text(candidate["statement"], exact=True)).to_have_count(1)
    expect(page.get_by_text("没有待审核的建议。")).to_be_visible()
    assert writes == [{"profile_revision": 1}, {"profile_revision": 2}]

    state["revision"] = 0
    facts.clear()
    page.reload()
    expect(page.get_by_text("没有待审核的建议。")).to_be_visible()
    assert not task_reads
    expand = page.get_by_role("button", name="查看任务经历建议")
    collapse = page.get_by_role("button", name="收起任务经历建议")
    expand.click()
    links = page.get_by_role("link", name="查看原任务", exact=True)
    expect(links).to_have_count(2)
    expect(links.first).to_have_attribute("href", "/research/" + task_candidates[0]["task_id"])
    for width in (1440, 390):
        page.set_viewport_size({"width": width, "height": 1000})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(args.output / f"S15-task-suggestions-{width}.png"), full_page=True)
    collapse.click()
    expect(links).to_have_count(0)
    expect(page.get_by_text("没有待审核的建议。")).to_be_visible()
    assert len(task_reads) == 1 and not task_reviews
    expand.click()
    page.get_by_role("button", name="暂不采纳", exact=True).first.click()
    expect(links).to_have_count(1)
    page.get_by_role("button", name="确认并保存", exact=True).click()
    expect(page.get_by_text("已加入用户确认的记忆。")).to_be_visible()
    assert task_reviews == [
        (task_candidates[0]["id"], "dismissal"),
        (task_candidates[1]["id"], "acceptance"),
    ]
    assert not errors and not unexpected, (errors, unexpected)
    browser.close()

print(
    "PASS: S15 1440/390, suggestion opt-in and collapse, source links, revision 0, dismissal, acceptance and reload."
)
