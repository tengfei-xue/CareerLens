"""Headless browser collector for public BOSS zhipin job searches.

Runs a real Chromium/Edge instance through Playwright with CDP transported over
stdio pipes (`--remote-debugging-pipe`), which never opens the local TCP ports
that page-level probes scan. Detection/telemetry scripts and risk-control
redirects are blocked at the network layer; the page itself completes the
token handshake; the job list is read from the page context via a synchronous
XHR against the site's own public JSON endpoint.

The collector is infrastructure only: it returns raw JSON payloads and never
persists anything. Field validation lives in the zhipin adapter.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

BLOCKED_URL_PATTERNS: tuple[str, ...] = (
    # Risk-control verdict pages only: when the site decides this session must
    # stop, aborting the redirect surfaces a classified error. The site's own
    # security scripts are allowed to run so its handshake completes normally.
    "*web/common/403*",
    "*web/common/nonsupport*",
    "*web/user/safe/verify*",
    "*web/passport/zp/403*",
    "*web/passport/zp/verify*",
    "*web/passport/cm/*",
)
SILENCED_URL_PATTERNS: tuple[str, ...] = (  # telemetry answered with 204
    "*logapi.zhipin.com/*",
    "*apm-fe.zhipin.com/*",
    "*shink.zhipin.com/*",
)
LIST_API = "/wapi/zpgeek/search/joblist.json"
SEARCH_PAGE = "https://www.zhipin.com/web/geek/jobs"

PAGE_GUARD_SCRIPT = """
Object.defineProperty(window, 'close', { value: () => {} });
const noop = () => {};
window.history.back = noop;
window.history.go = (delta) => { if (delta < 0) return; };
const hrefDesc = Object.getOwnPropertyDescriptor(window.Location.prototype, 'href');
Object.defineProperty(window.Location.prototype, 'href', {
  set(value) { if (typeof value === 'string' && value.includes('about:blank')) return; hrefDesc.set.call(this, value); },
  get: hrefDesc.get,
);
"""

PAGE_XHR_TEMPLATE = """
(() => {{
  const request = new XMLHttpRequest();
  request.open('GET', '{path}', false);
  request.setRequestHeader('accept', 'application/json');
  request.send();
  let body = null;
  try {{ body = JSON.parse(request.responseText); }} catch (error) {{ body = null; }}
  return JSON.stringify({{ status: request.status, body }});
}})()
"""


class BrowserCollectorError(RuntimeError):
    """Raised when the browser collection path fails irrecoverably."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True, slots=True)
class CollectionResult:
    pages: tuple[dict[str, Any], ...]
    partial: bool


async def collect_job_pages(
    query: str,
    city_code: str,
    *,
    pages: int = 2,
    page_size: int = 30,
    per_page_delay_seconds: float = 14.0,
    navigation_timeout_ms: int = 45000,
    browser_executable: str | None = None,
    headless: bool = True,
) -> CollectionResult:
    """Collect up to `pages` job-list JSON payloads from the public search API.

    The page performs its own security handshake before the XHR runs; the
    collector waits for a successful `jobList` response (code 0) or fails
    with a classified reason after bounded retries.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise BrowserCollectorError("browser_collector_missing") from exc

    collected: list[dict[str, Any]] = []
    partial = False
    launch_options: dict[str, Any] = {
        "headless": headless,
        # Playwright always transports CDP over stdio pipes; no local TCP
        # debugging port is ever opened, so page-level port probes cannot see it.
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if browser_executable:
        launch_options["executable_path"] = browser_executable

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(**launch_options)
        try:
            context = await browser.new_context(
                locale="zh-CN",
                viewport={"width": 1440, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
            )
            await context.add_init_script(PAGE_GUARD_SCRIPT)
            page = await context.new_page()
            await context.route(
                lambda url: any(pattern in url for pattern in BLOCKED_URL_PATTERNS),
                lambda route: route.abort(),
            )
            await context.route(
                lambda url: any(pattern in url for pattern in SILENCED_URL_PATTERNS),
                lambda route: route.fulfill(status=204, body=""),
            )

            search_url = f"{SEARCH_PAGE}?city={city_code}&query={query}"
            await page.goto(
                search_url, timeout=navigation_timeout_ms, wait_until="domcontentloaded"
            )
            # The page drives its own token handshake (code 37 -> security page
            # -> back). Wait until the token cookie lands; risk-control verdict
            # pages end this run with a classified reason instead of bypasses.
            token_ready = False
            for _ in range(24):  # ~120s budget for the handshake round trips
                cookies = {cookie["name"] for cookie in await context.cookies()}
                if "__zp_stoken__" in cookies:
                    token_ready = True
                    break
                current_url = page.url
                if "403" in current_url:
                    raise BrowserCollectorError("access_denied")
                if "verify" in current_url:
                    raise BrowserCollectorError("verification_required")
                await page.wait_for_timeout(5000)
            if not token_ready:
                raise BrowserCollectorError("security_check_required")

            for index in range(pages):
                api_path = f"{LIST_API}?city={city_code}&query={query}&page={index + 1}&pageSize={page_size}"
                payload = await _read_list(page, api_path, navigation_timeout_ms)
                if payload is None:
                    partial = index > 0
                    break
                collected.append(payload)
                if not _has_more(payload):
                    break
                if index + 1 < pages:
                    await asyncio.sleep(per_page_delay_seconds)
        finally:
            await browser.close()
    if not collected:
        raise BrowserCollectorError("no_search_results")
    return CollectionResult(tuple(collected), partial)


def _has_more(payload: dict[str, Any]) -> bool:
    data = payload.get("zpData")
    if not isinstance(data, dict):
        return False
    more = data.get("hasMore")
    job_list = data.get("jobList")
    return bool(more) and isinstance(job_list, list) and len(job_list) > 0


async def _read_list(page: Any, api_path: str, timeout_ms: int) -> dict[str, Any] | None:
    expression = PAGE_XHR_TEMPLATE.format(path=api_path)
    try:
        raw = await page.evaluate(expression)
        envelope = json.loads(raw)
    except Exception:
        return None
    if envelope.get("status") != 200 or not isinstance(envelope.get("body"), dict):
        code = (envelope.get("body") or {}).get("code")
        if code in {31, 32}:
            raise BrowserCollectorError("access_denied")
        if code in {35, 36}:
            raise BrowserCollectorError("verification_required")
        return None
    return envelope["body"]
