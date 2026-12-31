import assert from "node:assert/strict";
import test from "node:test";
import { fetchDiagnosticsAggregate, fetchDiagnosticSnapshots, recordDiagnosticSnapshot, requirementDigestInput, requirementItemForGap } from "./diagnostics-api.ts";
import type { DiagnosticGap } from "./diagnostics-aggregate.ts";

const roleId = "00000000-0000-4000-8000-000000000001";
const aggregate = {
  schema_version: "role-diagnostic-aggregate-v1",
  dimensions: [{ id: "backend", label: "后端语言与框架", short: "后端框架", my_score: 50, avg_requirement: 100, requirement_count: 2, role_count: 1 }],
  gaps: [{ key: "java", text: "熟悉 Java", dimension: "backend", dimension_label: "后端语言与框架", role_ids: [roleId], role_titles: ["后端工程师"], row_keys: [`${roleId}:1`], priority: "medium", prep_suggestion: null }],
  roles: [{ role_id: roleId, title: "后端工程师", company: "示例公司", location: "上海", score: 50, hits: 1, gaps: 1, total: 2 }],
  kpis: { score: 50, role_count: 1, hits: 1, total: 2, coverage: 50 },
};

test("uses server aggregate and persists snapshots without local timestamps", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  globalThis.fetch = async (input, init) => {
    calls.push(new Request(input, init));
    if (init?.method === "POST") return Response.json({ items: [{ id: "snapshot-1", at: "2026-12-21T00:00:00Z", scope: "全部目标", ...await new Request(input, init).json() }], revision: 1, limit: 50, created: true }, { status: 201 });
    return Response.json(calls.length === 1 ? aggregate : { items: [], revision: 0, limit: 50 });
  };
  try {
    assert.equal((await fetchDiagnosticsAggregate()).kpis.score, 50);
    assert.deepEqual(await fetchDiagnosticSnapshots(), []);
    const snapshots = await recordDiagnosticSnapshot({ score: 50, roles: 1, hits: 1, gaps: 1, scope: "全部目标" });
    assert.equal(snapshots[0]?.id, "snapshot-1");
    assert.equal(calls[2]?.method, "POST");
    assert.deepEqual(await calls[2]?.json(), { score: 50, roles: 1, hits: 1, gaps: 1, scope: "全部目标" });
  } finally { globalThis.fetch = original; }
});

test("rejects malformed aggregate rows and snapshot timestamps", async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async () => Response.json({ ...aggregate, kpis: { ...aggregate.kpis, score: "50" } });
    await assert.rejects(fetchDiagnosticsAggregate());
    globalThis.fetch = async () => Response.json({ items: [{ id: "bad", at: "not-a-date", score: null, roles: 0, hits: 0, gaps: 0, scope: "全部目标" }] });
    await assert.rejects(fetchDiagnosticSnapshots());
  } finally { globalThis.fetch = original; }
});

test("schedule bindings use requirement hashes instead of truncated titles", () => {
  assert.equal(requirementDigestInput("熟悉 Java"), '{"requirement":"熟悉 Java"}');
  const requirement = { line: 1, text: "熟悉 Java", status: "not_mentioned" as const, profile_entries: [] };
  const gap: DiagnosticGap = { key: "java", text: "熟悉 Java", roleIds: [roleId], roleTitles: ["后端工程师"], rowKeys: [`${roleId}:1`], dimension: "backend", dimensionLabel: "后端语言与框架", priority: "medium" };
  const diagnostics = { [roleId]: { requirements: [requirement] } } as unknown as Parameters<typeof requirementItemForGap>[2];
  const digests = new Map([[requirementDigestInput(requirement.text), "a".repeat(64)]]);
  assert.equal(requirementItemForGap([{ id: "item-1", origin: "requirement", focus: { role_id: roleId, requirement_sha256: "a".repeat(64) } }], gap, diagnostics, digests)?.id, "item-1");
  assert.equal(requirementItemForGap([{ id: "item-2", origin: "requirement", focus: { role_id: roleId, requirement_sha256: "b".repeat(64) } }], gap, diagnostics, digests), undefined);
});
