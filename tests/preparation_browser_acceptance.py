"""Fixture-only S05/S06 UI acceptance against an existing Next server.

Intercepts every API request, writes screenshots only to the supplied output,
and never touches a live API/database. This is not full-stack E2E evidence.
"""

import argparse
import copy
import json
from pathlib import Path
from urllib.parse import urlsplit

from cr_core.research.model_providers import active_route
from playwright.sync_api import expect, sync_playwright

ACTIVE_ROUTE = active_route(None)
ACTIVE_LABEL = {"qiniu": "七牛云", "zhipu": "智谱"}.get(
    ACTIVE_ROUTE.provider, ACTIVE_ROUTE.provider
)

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--base-url", default="http://127.0.0.1:3100")
parser.add_argument("--output", type=Path, default=Path(".local/preparation-browser-qa"))
parser.add_argument(
    "--next-dev",
    action="store_true",
    help="Run the StrictMode duplicate-read race check (Next dev server only)",
)
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
base = args.base_url.rstrip("/")


def uid(n):
    return f"00000000-0000-4000-8000-{n:012d}"


ROLE, DRAFT, TASK = uid(1), uid(2), uid(3)
STAMP, HASH = "2026-11-16T00:00:00Z", "a" * 64
SOURCE = "https://raw.githubusercontent.com/langchain-ai/langgraph/" + "a" * 40 + "/README.md"
MEMORY = {
    "id": uid(22),
    "revision": 2,
    "statement": "写过数据库恢复演练脚本",
    "excerpt": "写过数据库恢复演练脚本，覆盖检查点重建",
    "evidence_status": "self_reported",
}
checks, errors = [], []


class Fixture:
    def __init__(self, browser):
        self.calls, self.held, self.unhandled = [], [], []
        self.preference = "ok"
        self.convert = "ok"
        self.decision = "ok"
        self.read = "ok"
        self.context_error = None
        self.stale_reads = {}
        self.delayed_reads = []
        self.role = {
            "id": ROLE,
            "revision": 2,
            "title": "后端开发工程师",
            "company": "示例科技",
            "location": "上海",
            "source_kind": "manual",
            "source_url": None,
            "description": "Python 服务开发\r\nPostgreSQL 数据库设计\r\nAgent 任务恢复",
            "content_sha256": HASH,
            "created_at": STAMP,
            "archived": False,
        }
        self.context = {
            "schema_version": "role-preparation-context-v1",
            "role": self.role,
            "profile": {"revision": 4, "content_sha256": HASH},
            "comparison": {
                "schema_version": "role-profile-comparison-v1",
                "role_id": ROLE,
                "role_revision": 2,
                "role_sha256": HASH,
                "profile_revision": 4,
                "profile_sha256": HASH,
                "interpretation": "not_mentioned_means_unknown",
                "requirements": [
                    {"line": n, "text": line, "status": "not_mentioned", "profile_entries": []}
                    for n, line in enumerate(self.role["description"].splitlines(), 1)
                ],
            },
        }
        self.draft = None
        self.plan = None
        self.model_plan = None
        self.context_browser = browser.new_context(viewport={"width": 1440, "height": 1000})
        self.page = self.context_browser.new_page()
        self.page.set_default_timeout(12000)
        self.page.on("pageerror", lambda error: errors.append(str(error)))
        self.page.route("http://127.0.0.1:8000/**", self.api)
        self.page.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        self.page.route("https://fonts.gstatic.com/**", lambda route: route.abort())

    def seed(self, outputs=None, duration=600):
        self.draft = {
            "id": DRAFT,
            "digest": HASH,
            "created_at": STAMP,
            "snapshot": {
                "schema_version": "interview-preparation-plan-v1",
                "role": {
                    "id": ROLE,
                    "revision": 2,
                    "sha256": HASH,
                    "title": self.role["title"],
                    "company": self.role["company"],
                    "description": self.role["description"],
                },
                "profile": {"version_id": uid(4), "revision": 4, "sha256": HASH},
                "preparation_focus": [
                    {
                        "line": r["line"],
                        "role_requirement": r["text"],
                        "status": r["status"],
                        "related_background": r["profile_entries"],
                    }
                    for r in self.context["comparison"]["requirements"]
                ],
                "deliverables": outputs or ["gap_report", "interview_checklist"],
                "time_budget_seconds": duration,
                "generation": {
                    "kind": "deterministic_saved_text_comparison",
                    "external_processing": False,
                    "interpretation": "not_mentioned_means_unknown",
                },
            },
        }
        budget = {"max_rounds": 1, "max_results": 3, "timeout_seconds": duration}
        self.plan = {
            "task_id": TASK,
            "run_id": uid(5),
            "generation": 1,
            "task_status": "waiting_user",
            "digest": HASH,
            "snapshot": {
                "schema_version": "profile-plan-v1",
                "request": {
                    "goal": "后端岗位面试准备",
                    "profile": [
                        {
                            "statement": "Python 项目开发",
                            "excerpt": "Python 项目开发",
                            "evidence_status": "self_reported",
                        }
                    ],
                    "job": {
                        "title": self.role["title"],
                        "text": self.role["description"].replace("\r\n", "\n"),
                        "origin": "user_pasted_text",
                    },
                    "source_urls": [SOURCE],
                    "budget": budget,
                },
                "plan": {
                    "revision": 1,
                    "status": "pending_confirmation",
                    "content": {
                        "research_questions": ["Python 服务开发需要准备哪些内容"],
                        "gap_questions": ["补充岗位相关经历"],
                        "source_urls": [SOURCE],
                        "budget": budget,
                    },
                },
                "preparation": {
                    "retrieval_strategy": "published-keyword-v1",
                    "draft_id": DRAFT,
                    "draft_digest": HASH,
                    "role_id": ROLE,
                    "role_revision": 2,
                    "profile_version_id": uid(4),
                    "profile_revision": 4,
                    "deliverables": self.draft["snapshot"]["deliverables"],
                    "time_budget_seconds": duration,
                    "source_version_ids": [uid(6)],
                },
            },
        }

    def prefs(self, route):
        route.fulfill(
            json={
                "revision": 0,
                "time_budget_seconds": 1200,
                "timezone": "Asia/Shanghai",
                "updated_at": None,
            }
        )

    def seed_siliconflow(self):
        self.seed()
        self.model_plan = copy.deepcopy(self.plan)
        self.model_plan.update(
            revision=1, plan_status="pending_confirmation", run_status="waiting_user"
        )
        snapshot = self.model_plan["snapshot"]
        snapshot["schema_version"] = "profile-plan-v2"
        snapshot["plan"]["model_consent"] = {
            "consent_version": "model-consent-v1",
            "purpose": "bounded_job_report",
            "data_categories": [
                "profile_facts",
                "job_description",
                "research_questions",
                "sealed_source_evidence",
            ],
            "processing": {
                "provider": "zhipu",
                "model": "glm-5.3-flash",
                "endpoint_id": "zhipu-paas-chat-completions",
                "graph_version": "research-model-v2",
                "payload_version": "preparation-report-payload-v3",
                "adapter_version": "deepseek-strict-preparation-report-v3",
                "report_schema": "research-report-v1",
            },
            "limits": {
                "request_limit": 1,
                "input_ceiling": 4000,
                "output_ceiling": 1200,
                "payload_bytes": 16384,
                "response_bytes": 32768,
                "network_deadline_seconds": 60,
            },
            "pricing": {
                "pricing_version": "fixture-pricing",
                "pricing_sha256": HASH,
                "currency": "CNY",
                "input_micro_per_million": 2000000,
                "output_micro_per_million": 8000000,
                "fixed_micro": 0,
                "rounding_rule": "ceil_total_v1",
                "upper_bound_evidence_sha256": HASH,
                "billing_output_ceiling": 1200,
            },
            "authorization": {
                "account_id": uid(7),
                "authorization_version": "fixture-authorization",
                "authorization_digest": HASH,
            },
            "quota": {
                "request_limit": 1,
                "input_token_limit": 4000,
                "output_token_limit": 1200,
                "cost_limit_micro": 250000,
            },
            "valid_from": STAMP,
            "expires_at": "2026-11-30T00:00:00Z",
            "config_digest": HASH,
        }

    def api(self, route):
        req = route.request
        path = urlsplit(req.url).path
        body = req.post_data_json if req.method == "POST" else None
        self.calls.append((req.method, path, copy.deepcopy(body)))
        if req.method == "GET" and path in self.stale_reads and not self.stale_reads[path]:
            self.stale_reads[path] = True
            self.delayed_reads.append(route)
            return
        if path == "/v1/preferences":
            if self.preference == "hold":
                self.held.append(route)
            else:
                self.prefs(route)
        elif path == "/v1/memory/reuse":
            route.fulfill(json={"enabled": True, "revision": 1})
        elif path == "/v1/memory/facts":
            route.fulfill(
                json={
                    "page": 0,
                    "facts": [
                        {
                            **MEMORY,
                            "status": "active",
                            "expires_at": None,
                            "provenance_kind": "user_entered",
                            "created_at": STAMP,
                            "updated_at": STAMP,
                            "confirmed_at": STAMP,
                        },
                    ],
                }
            )
        elif path == f"/v1/roles/{ROLE}/preparation-context":
            if self.context_error:
                status, code = self.context_error
                route.fulfill(status=status, json={"error": {"code": code}})
            else:
                route.fulfill(json=self.context)
        elif path == "/v1/interview-preparation-plans" and req.method == "POST":
            self.seed(body["deliverables"], body["time_budget_seconds"])
            if "decisions_sha256" in self.context:
                assert body["decisions_sha256"] == self.context["decisions_sha256"]
                snapshot = self.draft["snapshot"]
                snapshot["schema_version"] = "interview-preparation-plan-v2"
                snapshot["decisions_sha256"] = body["decisions_sha256"]
                snapshot["preparation_focus"][0]["self_report_status"] = "has_experience"
            if "memory_references" in body:
                assert body["memory_references"] == [
                    {"id": MEMORY["id"], "revision": MEMORY["revision"]}
                ]
                self.draft["snapshot"]["memory_selection"] = [MEMORY]
                self.plan["snapshot"]["request"]["profile"].append(
                    {key: MEMORY[key] for key in ("statement", "excerpt", "evidence_status")}
                )
            route.fulfill(json=self.draft)
        elif path == f"/v1/interview-preparation-plans/{DRAFT}":
            route.fulfill(json=self.draft)
        elif path == f"/v1/interview-preparation-plans/{DRAFT}/research-plan":
            assert body == {"digest": HASH}
            if self.convert == "no_source":
                route.fulfill(status=422, json={"error": {"code": "NO_RELEVANT_PUBLISHED_SOURCE"}})
            else:
                route.fulfill(json=self.plan)
        elif path == f"/v1/research-tasks/{TASK}/plan":
            if self.model_plan is not None:
                route.fulfill(status=404, json={})
            elif self.read == "fail":
                route.fulfill(status=503, json={})
            else:
                route.fulfill(json=self.plan)
        elif path == f"/v1/research-tasks/{TASK}/plan/decision":
            assert body == {
                "revision": self.plan["snapshot"]["plan"]["revision"],
                "digest": self.plan["digest"],
                "decision": "confirmed",
            }
            if self.decision != "inflight":
                self.plan["snapshot"]["plan"]["status"] = "confirmed"
                self.plan["task_status"] = "queued"
            if self.decision == "unknown":
                self.read = "fail"
            if self.decision in ("lost", "unknown", "inflight"):
                route.abort()
            else:
                route.fulfill(json=self.plan)
        elif path == f"/v1/research-tasks/{TASK}/model-plan":
            if self.model_plan is None:
                route.fulfill(status=404, json={})
            else:
                route.fulfill(json=self.model_plan)
        elif path == f"/v1/research-tasks/{TASK}/activity":
            assert req.method == "GET"
            route.fulfill(
                json={"task_id": TASK, "current_run_id": uid(5), "items": [], "next_before": None}
            )
        elif path == f"/v1/research-tasks/{TASK}":
            route.fulfill(
                json={
                    "id": TASK,
                    "goal": "后端岗位面试准备",
                    "status": "queued",
                    "current_run_id": uid(5),
                    "version": 1,
                    "generation": 1,
                    "run_status": "queued",
                    "cancel_requested": False,
                    "pause_requested": False,
                    "error_code": None,
                    "delivery_recovery": None,
                }
            )
        elif path.endswith("/events"):
            route.fulfill(content_type="text/event-stream", body=": fixture heartbeat\n\n")
        else:
            self.unhandled.append((req.method, path))
            route.fulfill(status=503, json={})

    def open(self, path):
        self.page.goto(base + path)
        self.page.wait_for_load_state("networkidle")

    def posts(self, suffix):
        return [
            body for method, path, body in self.calls if method == "POST" and path.endswith(suffix)
        ]

    def close(self):
        assert not self.unhandled, self.unhandled
        self.context_browser.close()


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    try:
        # Reconnaissance at the real rendered entry precedes interaction selectors.
        f = Fixture(browser)
        f.context["decisions_sha256"] = "e" * 64
        f.context["decisions"] = [
            {
                "requirement_line": item["line"],
                "requirement_sha256": "f" * 64,
                "revision": 1 if index == 0 else 0,
                "is_current": index == 0,
                "status": "has_experience" if index == 0 else None,
                "detail": "开发过服务" if index == 0 else None,
                "origin": "user_self_report" if index == 0 else None,
            }
            for index, item in enumerate(f.context["comparison"]["requirements"])
        ]
        f.preference = "hold"
        f.open(f"/research/new?roleId={ROLE}")
        page = f.page
        (args.output / "setup-dom.txt").write_text(
            page.locator("main").inner_text(), encoding="utf-8"
        )
        expect(page.get_by_role("heading", name="设置本次面试准备")).to_be_visible()
        expect(page.get_by_text("已补充相关经历", exact=True)).to_be_visible()
        assert page.locator("main input").count() == 5
        assert not [call for call in f.calls if call[1].startswith("/v1/memory/")]
        short = page.get_by_role("radio", name="10 分钟")
        short.check()
        page.get_by_role("checkbox", name="技能提升建议").check()
        for route in f.held:
            f.prefs(route)
        expect(short).to_be_checked()
        page.reload()
        expect(page.get_by_role("checkbox", name="技能提升建议")).to_be_checked()
        expect(short).to_be_checked()
        f.preference = "ok"
        for route in f.held:
            try:
                f.prefs(route)
            except Exception:
                pass  # A previous navigation may already have cancelled this held response.
        f.held.clear()
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                f"setup overflow {width}"
            )
            page.screenshot(path=str(args.output / f"S05-{width}.png"), full_page=True)
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.get_by_role("button", name="选用长期记忆（可选）").click()
        page.get_by_role("checkbox", name=MEMORY["statement"]).check()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(args.output / f"S05-memory-{width}.png"), full_page=True)
        page.get_by_role("button", name="收起长期记忆").click()
        expect(page.get_by_text("已选 1 条", exact=True)).to_be_visible()
        page.get_by_role("button", name="生成任务方案", exact=True).dblclick()
        expect(page).to_have_url(base + f"/research/{TASK}/plan", timeout=15000)
        expect(page.get_by_role("heading", name="确认任务方案")).to_be_visible()
        expect(page.get_by_text("本次选用的长期记忆（1 条）", exact=True)).to_be_visible()
        expect(page.get_by_text(MEMORY["excerpt"], exact=True)).to_be_visible()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(args.output / f"S06-memory-{width}.png"), full_page=True)
        page.set_viewport_size({"width": 1440, "height": 1000})
        expect(page.get_by_role("checkbox")).not_to_be_checked()
        start = page.get_by_role("button", name="确认并开始任务")
        expect(start).to_be_disabled()
        assert len(f.posts("/interview-preparation-plans")) == 1
        assert len(f.posts("/research-plan")) == 1
        assert len([call for call in f.calls if call[1] == "/v1/memory/facts"]) == 1
        checks.append("explicit_memory_selection_frozen_before_consent")
        checks.append("two_input_groups_restore_and_single_submission")

        disclosure = page.get_by_role("button", name="数据使用说明", exact=True)
        disclosure.click()
        expect(page.get_by_role("dialog")).to_be_visible()
        expect(page.get_by_role("checkbox")).not_to_be_checked()
        # Native modal dialogs may cycle through browser chrome (body is active),
        # but no underlying page control may receive keyboard/programmatic focus.
        for key in ("Shift+Tab", "Tab", "Tab", "Tab"):
            page.keyboard.press(key)
            assert page.evaluate(
                "document.activeElement === document.body || document.activeElement.closest('dialog') !== null"
            )
        page.evaluate("document.querySelector('.review-consent-line input').focus()")
        assert page.evaluate("document.activeElement.closest('.review-consent-line') === null")
        page.screenshot(path=str(args.output / "S06-disclosure.png"), full_page=True)
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).not_to_be_visible()
        expect(disclosure).to_be_focused()
        page.get_by_role("checkbox").check()
        f.plan["snapshot"]["plan"]["revision"] = 2
        f.plan["digest"] = "b" * 64
        page.get_by_role("button", name="重新读取", exact=True).click()
        expect(page.locator(".review-version")).to_contain_text("第 2 版")
        expect(page.get_by_role("checkbox")).not_to_be_checked()
        expect(start).to_be_disabled()
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 1000})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                f"review overflow {width}"
            )
            if width == 390:
                assert page.locator(".page-head").bounding_box()["height"] < 180
                assert page.locator(".page-title").evaluate(
                    "el => parseFloat(getComputedStyle(el).fontSize) <= 26"
                )
            page.screenshot(path=str(args.output / f"S06-{width}.png"), full_page=True)
        page.get_by_role("checkbox").check()
        start.click()
        expect(page).to_have_url(base + f"/research/{TASK}")
        assert len(f.posts("/decision")) == 1
        checks.append("compact_dialog_keyboard_consent_version_and_confirm")
        f.close()

        f = Fixture(browser)
        f.convert = "no_source"
        f.open(f"/research/new?roleId={ROLE}")
        f.page.get_by_role("button", name="生成任务方案", exact=True).click()
        failure = f.page.locator("main").get_by_role("alert")
        expect(failure).to_contain_text("暂时没有可引用的岗位资料")
        expect(failure.get_by_role("link", name="查看岗位学习资料")).to_have_attribute(
            "href", f"/sources?roleId={ROLE}&draftId={DRAFT}"
        )
        expect(f.page.locator(".setup-draft-status")).to_contain_text("草案已保存")
        f.page.reload()
        retry = f.page.get_by_role("button", name="重试生成任务方案")
        expect(retry).to_be_visible()
        expect(f.page.get_by_role("radio", name="20 分钟")).to_be_checked()
        retry.click()
        expect(failure).to_contain_text("暂时没有可引用的岗位资料")
        expect(f.page.locator(".setup-draft-status")).to_contain_text("草案已保存")
        assert len(f.posts("/interview-preparation-plans")) == 1
        f.page.get_by_role("link", name="恢复此草案").click()
        expect(retry).to_be_visible()
        f.page.get_by_role("link", name="重新读取并修改设置").click()
        expect(f.page.get_by_role("button", name="生成任务方案", exact=True)).to_be_enabled()
        expect(f.page.get_by_role("radio", name="20 分钟")).to_be_checked()
        assert "new=" not in f.page.url
        checks.append("conversion_failure_refresh_original_draft_and_edit_recovery")
        f.close()

        for mode in ("lost", "unknown"):
            f = Fixture(browser)
            f.seed()
            f.decision = mode
            f.open(f"/research/{TASK}/plan")
            f.page.get_by_role("checkbox").check()
            f.page.get_by_role("button", name="确认并开始任务").click()
            if mode == "unknown":
                expect(f.page.locator("main").get_by_role("alert")).to_contain_text(
                    "确认结果暂时无法核实"
                )
                expect(f.page.get_by_role("button", name="确认并开始任务")).to_be_disabled()
                expect(f.page.get_by_role("checkbox")).not_to_be_checked()
                f.page.screenshot(
                    path=str(args.output / "S06-confirmation-unknown.png"), full_page=True
                )
                f.read = "ok"
                f.page.get_by_role("button", name="重新读取当前状态", exact=True).click()
            expect(f.page).to_have_url(base + f"/research/{TASK}")
            assert len(f.posts("/decision")) == 1
            checks.append(f"confirmation_{mode}_readback_no_duplicate_write")
            f.close()

        f = Fixture(browser)
        f.seed()
        f.plan["snapshot"]["plan"]["status"] = "confirmed"
        f.plan["task_status"] = "queued"
        f.open(f"/research/{TASK}/plan")
        expect(f.page.get_by_text("此方案已确认，内容保持只读。")).to_be_visible()
        nav = f.page.get_by_role("navigation", name="主导航")
        expect(nav.get_by_role("link", name="准备任务")).to_have_attribute("aria-current", "page")
        f.page.reload()
        expect(f.page.get_by_text("此方案已确认，内容保持只读。")).to_be_visible()
        expect(nav.get_by_role("link", name="准备任务")).to_have_attribute("aria-current", "page")
        assert f.page.url.endswith("/plan")
        assert f.page.get_by_role("checkbox").count() == 0
        assert not f.posts("/decision")
        checks.append("confirmed_plan_stays_readonly_until_explicit_navigation")
        f.close()

        f = Fixture(browser)
        f.seed()
        f.decision = "inflight"
        f.open(f"/research/{TASK}/plan")
        expect(
            f.page.get_by_role("navigation", name="主导航").get_by_role("link", name="新建准备")
        ).to_have_attribute("aria-current", "page")
        f.page.get_by_role("checkbox").check()
        f.page.get_by_role("button", name="确认并开始任务").click()
        expect(f.page.locator("main").get_by_role("alert")).to_contain_text("尚未有最终结果")
        expect(f.page.get_by_role("button", name="确认并开始任务")).to_be_disabled()
        f.page.get_by_role("button", name="重新读取当前状态", exact=True).click()
        expect(f.page.locator("main").get_by_role("alert")).to_contain_text("尚未有最终结果")
        expect(f.page.get_by_role("checkbox")).to_be_disabled()
        assert len(f.posts("/decision")) == 1
        f.plan["snapshot"]["plan"]["status"] = "confirmed"
        f.plan["task_status"] = "queued"
        f.page.get_by_role("button", name="重新读取当前状态", exact=True).click()
        expect(f.page).to_have_url(base + f"/research/{TASK}")
        checks.append("pending_readback_keeps_inflight_confirmation_locked")
        f.close()

        if args.next_dev:
            # Next dev StrictMode starts two reads. Older failures cannot override
            # the later successful plan/draft response or open a partial review.
            f = Fixture(browser)
            f.seed()
            f.stale_reads = {
                f"/v1/research-tasks/{TASK}/plan": False,
                f"/v1/interview-preparation-plans/{DRAFT}": False,
            }
            f.open(f"/research/{TASK}/plan")
            expect(f.page.get_by_role("checkbox")).to_be_visible()
            assert len(f.delayed_reads) == 2
            for route in f.delayed_reads:
                route.fulfill(status=503, json={})
            f.page.get_by_role("button", name="重新读取", exact=True).click()
            expect(f.page.get_by_role("checkbox")).to_be_visible()
            expect(f.page.locator("main").get_by_role("alert")).to_have_count(0)
            f.page.get_by_role("checkbox").check()
            expect(f.page.get_by_role("button", name="确认并开始任务")).to_be_enabled()
            checks.append("strict_mode_old_plan_and_draft_failures_cannot_override_current")
            f.close()

        f = Fixture(browser)
        f.context_error = (404, "PROFILE_NOT_FOUND")
        f.open(f"/research/new?roleId={ROLE}")
        expect(f.page.get_by_role("heading", name="先完善个人背景")).to_be_visible()
        assert not f.posts("/interview-preparation-plans")
        checks.append("missing_background_has_actionable_empty_state")
        f.close()

        f = Fixture(browser)
        f.seed_siliconflow()
        f.draft["snapshot"]["memory_selection"] = [MEMORY]
        f.model_plan["snapshot"]["request"]["profile"].append(
            {key: MEMORY[key] for key in ("statement", "excerpt", "evidence_status")}
        )
        f.open(f"/research/{TASK}/plan")
        page = f.page
        expect(page.get_by_role("heading", name="确认任务方案")).to_be_visible()
        consent = page.get_by_role("checkbox", name="我已阅读并同意本次任务的数据使用说明")
        start = page.get_by_role("button", name="确认并开始任务")
        trigger = page.get_by_role("button", name="数据使用说明", exact=True)
        dialog = page.get_by_role("dialog", name="本次任务的数据使用说明")
        expect(page.locator("main")).to_contain_text(f"{ACTIVE_LABEL} · {ACTIVE_ROUTE.model}")
        for width in (1440, 768, 390):
            page.set_viewport_size({"width": width, "height": 844})
            expect(start).to_be_disabled()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(args.output / f"S06-siliconflow-{width}.png"), full_page=True)
            trigger.click()
            expect(dialog).to_contain_text(f"发送至 {ACTIVE_LABEL}（{ACTIVE_ROUTE.model}）")
            expect(dialog).to_contain_text("本次选用的 1 条长期记忆")
            expect(dialog).to_contain_text("费用上限 ¥0.25")
            expect(dialog).to_contain_text("授权有效期")
            assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth")
            page.screenshot(path=str(args.output / f"S06-siliconflow-disclosure-{width}.png"))
            page.keyboard.press("Escape")
            expect(dialog).not_to_be_visible()
            expect(trigger).to_be_focused()
            expect(consent).not_to_be_checked()
        assert not [call for call in f.calls if call[0] != "GET"]
        checks.append("siliconflow_disclosure_shows_provider_fee_and_scope_without_authorizing")
        f.close()

        assert not errors, errors
        (args.output / "result.json").write_text(
            json.dumps(
                {"kind": "fixture_browser_acceptance", "checks": checks, "page_errors": errors},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(json.dumps({"passed": len(checks), "checks": checks}, ensure_ascii=False))
    finally:
        browser.close()
