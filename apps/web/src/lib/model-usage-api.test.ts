import assert from "node:assert/strict";
import { test } from "node:test";
import { fetchModelUsage, usageMoney, usageReceipt, type UsageItem } from "./model-usage-api.ts";

const id = "00000000-0000-4000-8000-000000000001";
const row: UsageItem = {
  task_id: id, run_id: id, operation_id: id, created_at: "2026-12-20T10:20:30Z",
  provider: "qiniu", model: "test-model", cost_status: "REPORTED", held_cost_micro: "262144",
  reported_estimate_micro: "27142", invoice_cost_micro: null, reported_input_tokens: 3803, reported_output_tokens: 2442,
};
const page = { summary: { requests: 1, pending: 1, held_micro: "262144", settled_micro: "0" }, items: [row], offset: 0 };

test("usage is private, bounded, and displays exact micro amounts", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    assert.equal(String(url), "http://127.0.0.1:8000/v1/privacy/model-usage?limit=10&offset=0");
    assert.equal(init?.cache, "no-store");
    assert.equal(init?.credentials, "include");
    return Response.json(page);
  };
  try {
    assert.deepEqual(await fetchModelUsage(0, new AbortController().signal), page);
    assert.equal(usageMoney("1"), "¥0.000001");
    assert.equal(usageMoney("262144"), "¥0.262144");
    assert.equal(usageMoney("12345678901234567890"), "¥12345678901234.567890");
  } finally { globalThis.fetch = original; }
});

test("rejects contradictory billing state and omits extraneous data from the receipt", async () => {
  const original = globalThis.fetch;
  try {
    for (const invalid of [{ cost_status: "UNKNOWN_STATUS" }, { invoice_cost_micro: "0" },
      { cost_status: "RECONCILED" }, { reported_input_tokens: null }, { held_cost_micro: "-1" }]) {
      globalThis.fetch = async () => Response.json({ ...page, items: [{ ...row, ...invalid }] });
      await assert.rejects(fetchModelUsage(0, new AbortController().signal), /用量格式无效/);
    }
    const extra = { ...row, prompt: "private", answer: "private" };
    assert.deepEqual(JSON.parse(await usageReceipt(extra).blob.text()), { ...row, currency: "CNY" });
  } finally { globalThis.fetch = original; }
});
