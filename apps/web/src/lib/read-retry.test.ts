import assert from "node:assert/strict";
import test from "node:test";
import { readFetch, readWithRetry } from "./read-retry.ts";

const wait = (ms: number) => new Promise((resolve) => { setTimeout(resolve, ms); });

test("a read that runs out the clock is retried and then succeeds", async () => {
  let attempts = 0;
  const value = await readWithRetry(async (signal) => {
    attempts += 1;
    if (attempts === 1) {
      await new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
    }
    return "workspace";
  }, { timeoutMs: 20, delayMs: 0 });

  assert.equal(value, "workspace");
  assert.equal(attempts, 2);
});

test("a read that keeps timing out surfaces the timeout instead of hanging", async () => {
  let attempts = 0;
  await assert.rejects(readWithRetry(async (signal) => {
    attempts += 1;
    await new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
  }, { timeoutMs: 20, delayMs: 0, attempts: 3 }), (error: unknown) => error instanceof Error && error.name === "TimeoutError");
  assert.equal(attempts, 3);
});

test("HTTP status, malformed data and caller cancel are never retried", async () => {
  for (const failure of [
    Object.assign(new Error("unauthorized"), { status: 401 }),
    Object.assign(new Error("server"), { status: 503 }),
    new TypeError("network down"),
    new Error("岗位数据格式无法识别"),
  ]) {
    let attempts = 0;
    await assert.rejects(readWithRetry(async () => { attempts += 1; throw failure; }, { delayMs: 0 }), failure);
    assert.equal(attempts, 1);
  }

  const caller = new AbortController();
  let attempts = 0;
  const pending = readWithRetry((signal) => {
    attempts += 1;
    return new Promise((_, reject) => {
      if (signal.aborted) { reject(signal.reason); return; }
      signal.addEventListener("abort", () => reject(signal.reason));
    });
  }, { timeoutMs: 5000, delayMs: 0, signal: caller.signal });
  await wait(0);
  caller.abort(new Error("用户离开页面"));
  await assert.rejects(pending, (error: unknown) => error === caller.signal.reason);
  assert.equal(attempts, 1);
});

test("a slow response body does not abort a read that already connected", async () => {
  let attempts = 0;
  const value = await readWithRetry(async () => {
    attempts += 1;
    await wait(60);
    return "late body";
  }, { timeoutMs: 20, delayMs: 0 });
  assert.equal(value, "late body");
  assert.equal(attempts, 1);
});

test("readFetch keeps the caller method and body and retries its own timeout", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  try {
    globalThis.fetch = async (input, init) => {
      calls.push(new Request(input, init));
      if (calls.length === 1) {
        await new Promise((_, reject) => init?.signal?.addEventListener("abort", () => reject(init?.signal?.reason)));
      }
      return Response.json({ ok: true });
    };
    const response = await readFetch("http://127.0.0.1:8000/v1/roles", { cache: "no-store" }, { timeoutMs: 20, delayMs: 0 });
    assert.equal((await response.json() as { ok: boolean }).ok, true);
    assert.equal(calls.length, 2);
    assert.ok(calls.every((call) => call.method === "GET" && call.cache === "no-store"));
  } finally { globalThis.fetch = original; }
});

test("readFetch never replays a write", async () => {
  const original = globalThis.fetch;
  let attempts = 0;
  try {
    globalThis.fetch = async (input, init) => {
      attempts += 1;
      await new Promise((_, reject) => init?.signal?.addEventListener("abort", () => reject(init?.signal?.reason)));
      return new Response(null, { status: 204 });
    };
    await assert.rejects(readFetch("http://127.0.0.1:8000/v1/roles/1", { method: "PUT" }, { timeoutMs: 20, delayMs: 0 }));
    assert.equal(attempts, 1);
  } finally { globalThis.fetch = original; }
});

test("readFetch leaves a caller-owned signal completely alone", async () => {
  const original = globalThis.fetch;
  let attempts = 0;
  try {
    globalThis.fetch = async (input, init) => {
      attempts += 1;
      await new Promise((_, reject) => init?.signal?.addEventListener("abort", () => reject(init?.signal?.reason)));
      return Response.json({ ok: true });
    };
    const caller = AbortSignal.timeout(20);
    await assert.rejects(readFetch("http://127.0.0.1:8000/v1/research-tasks/1/report", { signal: caller }));
    assert.equal(attempts, 1);
  } finally { globalThis.fetch = original; }
});