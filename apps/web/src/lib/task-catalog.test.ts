import assert from "node:assert/strict";
import { test } from "node:test";
import { latestRoleReports, dropSupersededWaiting, fetchResultCatalog, fetchTaskCatalog, fetchTaskOverview, type OverviewTask } from "./task-catalog.ts";

const item = { task_id: "00000000-0000-4000-8000-000000000001", goal: "SQL面试准备",
  status: "partial", current_run_id: null, created_at: "2026-11-15T12:00:00Z",
  updated_at: "2026-11-15T12:00:00Z", completed_at: null, report_available: false,
  task_kind: "interview_preparation", role_id: null, role_title: null, role_company: null,
  deliverables: [], generation: 1, report_revision: null };
test("catalog filters, search and cursor are encoded and availability stays explicit", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = new URL(String(input));
    assert.equal(url.pathname, "/v1/research-results");
    assert.equal(url.searchParams.get("query"), "SQL & API");
    assert.equal(url.searchParams.get("cursor"), "a+b=");
    assert.equal(url.searchParams.get("role_id"), item.task_id);
    assert.equal(url.searchParams.get("task_kind"), "interview_preparation");
    assert.equal(url.searchParams.get("deliverable"), "gap_report");
    assert.equal(url.searchParams.get("date_from"), "2026-11-01");
    assert.equal(url.searchParams.get("date_to"), "2026-11-30");
    assert.equal(url.searchParams.get("timezone"), "Asia/Shanghai");
    return Response.json({ items: [item], next_cursor: null });
  };
  try {
    const result = await fetchTaskCatalog({ resultsOnly: true, cursor: "a+b=", query: " SQL & API ",
      roleId: item.task_id, taskKind: "interview_preparation", deliverable: "gap_report",
      dateFrom: "2026-11-01", dateTo: "2026-11-30", timezone: "Asia/Shanghai" });
    assert.equal(result.items[0].report_available, false);
  } finally { globalThis.fetch = original; }
});
test("catalog page mode uses server pagination and validates its metadata", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = new URL(String(input));
    assert.equal(url.searchParams.get("page"), "2");
    assert.equal(url.searchParams.get("page_size"), "20");
    assert.equal(url.searchParams.get("limit"), "20");
    return Response.json({ items: [item], next_cursor: null, page: 2, page_size: 20, total: 21, total_pages: 2 });
  };
  try {
    const result = await fetchTaskCatalog({ page: 2 });
    assert.deepEqual(result.pagination, { page: 2, page_size: 20, total: 21, total_pages: 2 });
    await assert.rejects(fetchTaskCatalog({ page: 2, cursor: "old" }));
    globalThis.fetch = async () => Response.json({ items: [], next_cursor: null, page: 1, page_size: 20, total: 0, total_pages: 1 });
    await assert.rejects(fetchTaskCatalog({ page: 2 }));
  } finally { globalThis.fetch = original; }
});
test("malformed catalog and HTTP failures do not appear as an empty success", async () => {
  const original = globalThis.fetch;
  try {
    for (const body of [null, { items: [], next_cursor: "" },
      { items: [{ ...item, task_id: "../settings" }], next_cursor: null },
      { items: [{ ...item, report_available: "true" }], next_cursor: null }]) {
      globalThis.fetch = async () => Response.json(body);
      await assert.rejects(fetchTaskCatalog());
    }
    globalThis.fetch = async () => new Response(null, { status: 503 });
    await assert.rejects(fetchTaskCatalog(), { status: 503 });
  } finally { globalThis.fetch = original; }
});

test("result catalog loads one 100-item page and keeps the next cursor", async () => {
  const original = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = async (input) => {
    const url = new URL(String(input));
    calls.push(url.searchParams.get("limit") ?? "");
    assert.equal(url.searchParams.get("cursor"), null);
    return Response.json({ items: [item], next_cursor: "cursor-1" });
  };
  try {
    const result = await fetchResultCatalog();
    assert.deepEqual(calls, ["100"]);
    assert.equal(result.items.length, 1);
    assert.equal(result.next_cursor, "cursor-1");
    globalThis.fetch = async () => Response.json({ items: [item], next_cursor: null });
    assert.deepEqual(await fetchResultCatalog(), { items: [item], next_cursor: null });
  } finally { globalThis.fetch = original; }
});

const overview = (task_id: string, goal: string, updated_at: string): OverviewTask => ({
  task_id, goal, status: "waiting_user", updated_at, pending_action: "review_questions", report_available: false,
});
const finished = (task_id: string, goal: string, updated_at: string): OverviewTask => ({
  task_id, goal, status: "succeeded", updated_at, pending_action: null, report_available: true,
});

test("a stale todo is dropped once the same goal has a newer finished report", () => {
  const rows = dropSupersededWaiting(
    [overview("00000000-0000-4000-8000-000000000001", "Java 准备", "2026-12-04T05:01:00Z")],
    [finished("00000000-0000-4000-8000-000000000002", "Java 准备", "2026-12-07T11:49:00Z")],
  );
  assert.equal(rows.length, 0);
});

test("a todo newer than the finished report, or with a different goal, is kept", () => {
  const newer = overview("00000000-0000-4000-8000-000000000003", "Java 准备", "2026-12-08T09:00:00Z");
  const other = overview("00000000-0000-4000-8000-000000000004", "Go 准备", "2026-12-04T05:01:00Z");
  const rows = dropSupersededWaiting([newer, other],
    [finished("00000000-0000-4000-8000-000000000002", "Java 准备", "2026-12-07T11:49:00Z")]);
  assert.deepEqual(rows.map((row) => row.task_id), [newer.task_id, other.task_id]);
});

test("overview keeps blocked tasks separate and rejects unknown statuses there", async () => {
  const original = globalThis.fetch;
  const blocked = { ...overview("00000000-0000-4000-8000-000000000009", "Java 准备",
    "2026-12-08T09:00:00Z"), status: "reconciling" as const, pending_action: null };
  try {
    globalThis.fetch = async () => Response.json({
      current: null, waiting: [], results: [], blocked: [blocked],
    });
    const result = await fetchTaskOverview(new AbortController().signal);
    assert.deepEqual(result.blocked.map((row) => row.task_id), [blocked.task_id]);

    globalThis.fetch = async () => Response.json({
      current: null, waiting: [], results: [], blocked: [{ ...blocked, status: "succeeded" }],
    });
    await assert.rejects(fetchTaskOverview(new AbortController().signal));
  } finally { globalThis.fetch = original; }
});

// 待确认的草案带着用户的补充内容，执不执行只能由用户决定；另一个同目标任务完成不能替用户做这个决定。
test("a draft awaiting confirmation is kept even when the same goal has a newer finished report", () => {
  const draft = { ...overview("00000000-0000-4000-8000-000000000005", "Java 准备", "2026-12-08T11:57:03Z"), pending_action: "confirmation" as const };
  const rows = dropSupersededWaiting([draft],
    [finished("00000000-0000-4000-8000-000000000006", "Java 准备", "2026-12-08T11:58:23Z")]);
  assert.deepEqual(rows.map((row) => row.task_id), [draft.task_id]);
});

test("an unanswered question request older than the finished report is still dropped", () => {
  const stale = { ...overview("00000000-0000-4000-8000-000000000007", "Java 准备", "2026-12-04T05:01:00Z"), pending_action: "questions" as const };
  const rows = dropSupersededWaiting([stale],
    [finished("00000000-0000-4000-8000-000000000008", "Java 准备", "2026-12-07T11:49:00Z")]);
  assert.equal(rows.length, 0);
});

test("overview keeps legacy responses and rejects totals smaller than the report preview", async () => {
  const original = globalThis.fetch;
  const data = { current: null, blocked: [], waiting: [], results: [{ ...item, report_available: true, pending_action: null }] };
  const read = () => fetchTaskOverview(new AbortController().signal);
  try {
    globalThis.fetch = async () => Response.json(data);
    assert.equal((await read()).report_count, undefined);
    globalThis.fetch = async () => Response.json({ ...data, report_count: 22 });
    assert.equal((await read()).report_count, 22);
    globalThis.fetch = async () => Response.json({ ...data, report_count: 0 });
    await assert.rejects(read());
  } finally { globalThis.fetch = original; }
});

test("岗位直达最近一份可读报告，跨页寻找并在全部找到时停止", async (t) => {
  const role = { id: item.task_id };
  const older = "00000000-0000-4000-8000-000000000002";
  let calls = 0;
  t.mock.method(globalThis, "fetch", async (url: string) => {
    calls++;
    const cursor = new URL(url).searchParams.get("cursor");
    const row = { ...item, role_id: role.id };
    if (!cursor) return Response.json({ items: [row], next_cursor: "next" });
    assert.equal(cursor, "next");
    return Response.json({ items: [{ ...row, report_available: true, task_id: older }, { ...row, report_available: true }], next_cursor: "last" });
  });
  const reports = await latestRoleReports([role], new AbortController().signal);
  assert.equal(calls, 2);
  assert.equal(reports.get(role.id), "/research/" + older + "/report");
});
