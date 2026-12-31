import assert from "node:assert/strict";
import test from "node:test";
import { endAccountSession } from "./account-session.ts";

function stubFetch(status: number) {
  const original = globalThis.fetch;
  globalThis.fetch = (async () => new Response(null, { status })) as typeof fetch;
  return () => { globalThis.fetch = original; };
}

test("confirmed logout clears browser-local drafts", async () => {
  const restore = stubFetch(204);
  let cleared = 0;
  try {
    await endAccountSession(() => { cleared += 1; return true; });
  } finally { restore(); }
  assert.equal(cleared, 1);
});

test("unconfirmed logout keeps drafts because the session may still be active", async () => {
  const restore = stubFetch(503);
  let cleared = 0;
  try {
    await assert.rejects(endAccountSession(() => { cleared += 1; return true; }), /Logout not confirmed/);
  } finally { restore(); }
  assert.equal(cleared, 0);
});
