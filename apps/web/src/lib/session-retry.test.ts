import assert from "node:assert/strict";
import test from "node:test";
import { retryAfterSessionRace } from "./session-retry.ts";

test("retries a login cookie race once", async () => {
  let attempts = 0;
  const value = await retryAfterSessionRace(async () => {
    attempts += 1;
    if (attempts === 1) throw Object.assign(new Error("unauthorized"), { status: 401 });
    return "workspace";
  }, 0);

  assert.equal(value, "workspace");
  assert.equal(attempts, 2);
});

test("does not retry authorization or connection failures", async () => {
  for (const status of [403, 500]) {
    let attempts = 0;
    await assert.rejects(
      retryAfterSessionRace(async () => {
        attempts += 1;
        throw Object.assign(new Error("request failed"), { status });
      }, 0),
    );
    assert.equal(attempts, 1);
  }
  await assert.rejects(retryAfterSessionRace(async () => {
    throw new TypeError("network down");
  }, 0));
});
