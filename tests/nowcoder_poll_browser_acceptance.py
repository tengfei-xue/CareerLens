"""S03 browser regression with an explicitly delayed provider fixture."""

import os
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

run_id = "00000000-0000-4000-8000-000000000002"
target = "测试开发"
city = "重庆"
timestamp = "2026-11-23T09:00:00Z"
last_poll = 0
run_path = f"/v1/jobs/discovery-runs/{run_id}"


def run(status):
    complete = status == "succeeded"
    return {
        "id": run_id,
        "query": target,
        "city": city,
        "status": status,
        "error_code": None,
        "scanned_count": int(complete),
        "skipped_count": 0,
        "discovered_count": int(complete),
        "created_at": timestamp,
        "updated_at": timestamp,
    }


def api(route):
    global last_poll
    path = urlsplit(route.request.url).path
    if path == "/v1/profile":
        result = {
            "revision": 1,
            "content": {
                "basics": {"city": city, "target": target, "summary": ""},
                "work": [],
                "projects": [],
                "learning": [],
            },
        }
    elif path == "/v1/profile/job-intent":
        result = {
            "schema_version": "job-intent-suggestion-v1",
            "profile_revision": 1,
            "status": "confirmed",
            "target": target,
            "candidates": [],
        }
    elif path == "/v1/roles":
        result = []
    elif path == "/v1/jobs":
        complete = last_poll > 30
        result = {
            "schema_version": "job-discovery-snapshot-v1",
            "platforms": [
                {
                    "platform": "nowcoder",
                    "status": "available" if complete else "user_action_required",
                    "error_code": None,
                    "last_success_at": timestamp if complete else None,
                    "last_success_run": run("succeeded") if complete else None,
                    "latest_run": run("succeeded" if complete else "running"),
                    "records": [
                        {
                            "platform": "nowcoder",
                            "platform_job_id": 123456,
                            "title": "回归测试用岗位",
                            "company": "测试公司",
                            "city": city,
                            "salary": None,
                            "requirements": "熟悉自动化测试",
                            "duties": "维护测试流程",
                            "career": target,
                            "source_url": "https://www.nowcoder.com/jobs/detail/123456",
                            "fetched_at": timestamp,
                            "deliver_end": None,
                            "status": "active",
                        }
                    ]
                    if complete
                    else [],
                }
            ],
        }
    elif path == run_path:
        last_poll += 1
        result = run("succeeded" if last_poll > 30 else "running")
    else:
        route.fulfill(status=503, json={})
        return
    route.fulfill(json=result)


origin = os.getenv("ROLES_WEB_ORIGIN", "http://127.0.0.1:3000")
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page()
    # Compress only the polling intervals. The provider stays active for the
    # number of observations that previously exhausted the 90-second window.
    page.add_init_script("""
        const setTimeoutReal = window.setTimeout.bind(window);
        window.setTimeout = (callback, delay, ...args) =>
          setTimeoutReal(callback, delay === 3000 || delay === 10000 ? 10 : delay, ...args);
    """)
    page.route("http://127.0.0.1:8000/**", api)
    page.goto(origin + "/roles")
    expect(page.get_by_role("link", name="回归测试用岗位")).to_be_visible(timeout=15000)
    assert last_poll == 31, last_poll
    print("PASS S03 shows results after more than 30 active status observations")
    browser.close()
