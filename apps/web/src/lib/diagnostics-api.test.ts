import assert from "node:assert/strict";
import test from "node:test";
import { fetchDiagnosticsAggregate, fetchDiagnosticSnapshots, recordDiagnosticSnapshot, bindDiagnosticGaps, scopedAggregate, snapshotFromAggregate } from "./diagnostics-api.ts";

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

test("scope filters role labels, row identities, priority and snapshot together", async () => {
  const original = globalThis.fetch;
  const other = "00000000-0000-4000-8000-000000000002";
  const requirement = { line: 1, text: "熟悉 Java", status: "not_mentioned", profile_entries: [], requirement_sha256: "a".repeat(64) };
  const payload = {
    ...aggregate,
    roles: [
      { ...aggregate.roles[0], role_revision: 7, requirements: [requirement] },
      { ...aggregate.roles[0], role_id: other, requirements: [requirement], score: 0, total: 1, hits: 0 },
    ],
    gaps: [{ ...aggregate.gaps[0], priority: "high", role_ids: [roleId, other], role_titles: ["甲", "乙"], row_keys: [roleId + ":1", other + ":1"] }],
  };
  try {
    globalThis.fetch = async (url) => {
      assert.match(String(url), /include_requirements=true/);
      return Response.json(payload);
    };
    const results = await fetchDiagnosticsAggregate(undefined, true);
    assert.equal(results.roles[0]?.role_revision, 7);
    const scoped = scopedAggregate(results, new Set([other]), {})!;
    assert.deepEqual(scoped.gaps[0]?.roleTitles, ["乙"]);
    assert.deepEqual(scoped.gaps[0]?.rowKeys, [other + ":1"]);
    assert.equal(scoped.gaps[0]?.priority, "medium");
    assert.deepEqual(snapshotFromAggregate(scoped, "已投递"), { scope: "已投递", roles: 1, hits: 0, gaps: 1, score: 0 });
    const all = scopedAggregate(results, new Set([roleId, other]), {})!;
    const first = { id: "first", title: "差距自查 · 熟悉 Java", focus: { role_id: roleId, requirement_sha256: requirement.requirement_sha256 } };
    const second = { id: "second", title: "改过标题", focus: { ...first.focus, role_id: other } };
    const partial = bindDiagnosticGaps(results.roles, all.gaps, [first, { ...second, section_kind: "skill_recommendations" }]);
    assert.equal(partial.addedGapKeys.size, 0);
    assert.deepEqual(partial.pending.get("java"), [{ ...second.focus, requirement_line: 1 }]);
    const complete = bindDiagnosticGaps(results.roles, all.gaps, [first, { ...second, section_kind: "gap_report" }]);
    assert.equal(complete.addedGapKeys.has("java"), true);
    assert.equal(complete.pending.size, 0);
    globalThis.fetch = async () => Response.json(aggregate);
    await assert.rejects(fetchDiagnosticsAggregate(undefined, true));
  } finally { globalThis.fetch = original; }
});
