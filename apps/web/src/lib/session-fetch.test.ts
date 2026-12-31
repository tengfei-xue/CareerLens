import assert from "node:assert/strict";
import test from "node:test";
import { SESSION_EXPIRED_EVENT, sessionFetch, subscribeSessionExpired } from "./session-fetch.ts";

/* 跳转会把 window.location 整个换掉，测试里换成一个记录调用的替身。 */
function withLocation(): { calls: string[]; restore: () => void } {
  const original = (globalThis as { window?: unknown }).window;
  const calls: string[] = [];
  const store = new Map<string, string>();
  (globalThis as { window?: unknown }).window = {
    location: { origin: "http://127.0.0.1:3000", replace: (url: string) => { calls.push(url); } },
    sessionStorage: {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => { store.set(key, value); },
    },
    dispatchEvent: () => true,
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  return { calls, restore: () => { (globalThis as { window?: unknown }).window = original; } };
}

test("a LOGIN_REQUIRED answer sends the browser to the login entry", async () => {
  const originalFetch = globalThis.fetch;
  const location = withLocation();
  try {
    globalThis.fetch = async () => Response.json({ error: { code: "LOGIN_REQUIRED", message: "Login required" } }, { status: 401 });
    await sessionFetch("http://127.0.0.1:8000/v1/settings/model-providers");
    assert.deepEqual(location.calls, ["/auth"]);
  } finally {
    globalThis.fetch = originalFetch;
    location.restore();
  }
});

test("coming back still signed out does not bounce between login and the page", async () => {
  const originalFetch = globalThis.fetch;
  const location = withLocation();
  try {
    globalThis.fetch = async () => Response.json({ error: { code: "LOGIN_REQUIRED" } }, { status: 401 });
    await sessionFetch("http://127.0.0.1:8000/v1/settings/model-providers");
    await sessionFetch("http://127.0.0.1:8000/v1/preferences");
    await sessionFetch("http://127.0.0.1:8000/v1/roles");
    assert.deepEqual(location.calls, ["/auth"]);
  } finally {
    globalThis.fetch = originalFetch;
    location.restore();
  }
});

test("a 401 that is not LOGIN_REQUIRED never redirects", async () => {
  const originalFetch = globalThis.fetch;
  const location = withLocation();
  try {
    globalThis.fetch = async () => Response.json({ error: { code: "GATEWAY_REJECTED" } }, { status: 401 });
    await sessionFetch("http://127.0.0.1:8000/v1/settings/model-providers");
    globalThis.fetch = async () => new Response("<html>gateway</html>", { status: 401 });
    await sessionFetch("http://127.0.0.1:8000/v1/preferences");
    assert.deepEqual(location.calls, []);
  } finally {
    globalThis.fetch = originalFetch;
    location.restore();
  }
});

test("sessionFetch announces an expired session exactly once per 401 response", async () => {
  const originalFetch = globalThis.fetch;
  const originalWindow = (globalThis as { window?: unknown }).window;
  const target = new EventTarget();
  let notifications = 0;
  target.addEventListener(SESSION_EXPIRED_EVENT, () => { notifications += 1; });
  (globalThis as { window?: unknown }).window = target;
  try {
    globalThis.fetch = async () => new Response(null, { status: 401 });
    await sessionFetch("http://127.0.0.1:8000/v1/roles");
    assert.equal(notifications, 1);

    globalThis.fetch = async () => new Response(null, { status: 200 });
    await sessionFetch("http://127.0.0.1:8000/v1/roles");
    assert.equal(notifications, 1);
  } finally {
    globalThis.fetch = originalFetch;
    (globalThis as { window?: unknown }).window = originalWindow;
  }
});

test("the access probe handles its own 401 without recursively announcing expiry", async () => {
  const originalFetch = globalThis.fetch;
  const originalWindow = (globalThis as { window?: unknown }).window;
  const target = new EventTarget();
  let notifications = 0;
  target.addEventListener(SESSION_EXPIRED_EVENT, () => { notifications += 1; });
  (globalThis as { window?: unknown }).window = target;
  try {
    globalThis.fetch = async () => new Response(null, { status: 401 });
    await sessionFetch("http://127.0.0.1:8000/v1/admin/access");
    assert.equal(notifications, 0);
  } finally {
    globalThis.fetch = originalFetch;
    (globalThis as { window?: unknown }).window = originalWindow;
  }
});

test("session expiry subscriptions can be removed", async () => {
  const originalFetch = globalThis.fetch;
  const originalWindow = (globalThis as { window?: unknown }).window;
  const target = new EventTarget();
  (globalThis as { window?: unknown }).window = target;
  let notifications = 0;
  const unsubscribe = subscribeSessionExpired(() => { notifications += 1; });
  unsubscribe();
  try {
    globalThis.fetch = async () => new Response(null, { status: 401 });
    await sessionFetch("http://127.0.0.1:8000/v1/roles");
    assert.equal(notifications, 0);
  } finally {
    globalThis.fetch = originalFetch;
    (globalThis as { window?: unknown }).window = originalWindow;
  }
});
