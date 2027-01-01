import { test } from "node:test";
import assert from "node:assert/strict";
import { importDiagnosticGaps, removeScheduleItems, addScheduleItem, applySchedule, changeScheduleItem, fetchSchedule, importReportItem, importReportSchedule, importRequirementItem, parseSchedule, previewSchedule, scheduleEditChanges, scheduleEditDate, scheduleEditHint, scheduleEditSaveLabel, scheduleWeek, scheduleWeekItems, scheduleWeekMinutes, ScheduleApiError, validDay } from "./preparation-schedule-api.ts";
import { editableTitle } from "./practice-label.ts";

const id = "00000000-0000-0000-0000-000000000001";
const availability = { timezone: "Asia/Shanghai" as const, start_date: "2026-11-16", target_date: "2026-11-30", daily_minutes: 60, weekly_minutes: 180, preferred_weekdays: [1, 3, 5] };
const item = { id, title: "练习项目复盘", instructions: "", estimated_minutes: 60, priority: 1, origin: "manual" as const, status: "accepted" as const, scheduled_date: "2026-11-16", user_override: true, completion_note: "", completed_at: null, source_task_id: null, source_report_id: null };
const saved = { revision: 1, availability, items: [item], today: "2026-11-16", timezone: "Asia/Shanghai", updated_at: "2026-11-16T00:00:00Z" };
const roleFocus = { role_id: "00000000-0000-0000-0000-000000000002", role_revision: 2, role_sha256: "b".repeat(64), profile_revision: 4, profile_sha256: "c".repeat(64) };

test("schedule parser validates dates, state, source binding and duplicate identity", () => {
  assert.equal(parseSchedule(saved).items[0]?.id, id);
  for (const value of [
    { ...saved, today: "2026-02-30" }, { ...saved, revision: true },
    { ...saved, items: [item, item] }, { ...saved, items: [{ ...item, status: "completed" }] },
    { ...saved, availability: { ...availability, daily_minutes: 600 } },
    { ...saved, availability: { ...availability, preferred_weekdays: [1, 1] } },
    { ...saved, items: [{ ...item, origin: "report" }] },
    { ...saved, capacity: { limit: 500, used: 2, removed: 0 } },
    { ...saved, imported_count: -1 },
  ]) assert.throws(() => parseSchedule(value));
  assert.equal(validDay("2026-11-16"), true);
  assert.equal(validDay("2026-2-1"), false);
  assert.equal(parseSchedule({ ...saved, capacity: { limit: 500, used: 500, removed: 499 } }).capacity?.removed, 499);
  assert.match(new ScheduleApiError(422, "SCHEDULE_ITEM_LIMIT").message, /500.*已移除/);
  assert.match(new ScheduleApiError(404, "SCHEDULE_REPORT_ITEM_NOT_FOUND").message, /当前报告/);
});

test("week uses server calendar date across ISO year boundary", () => {
  assert.deepEqual(scheduleWeek("2027-01-01"), { start: "2026-12-28", end: "2027-01-03" });
});

test("requirement items have a focus binding but no report source", () => {
  const requirement = { ...item, origin: "requirement" as const, source_task_id: null, source_report_id: null, focus: { role_id: roleFocus.role_id, requirement_sha256: "d".repeat(64) } };
  assert.equal(parseSchedule({ ...saved, items: [requirement], item_id: id }).items[0]?.origin, "requirement");
  assert.throws(() => parseSchedule({ ...saved, items: [{ ...requirement, focus: undefined }] }));
  assert.throws(() => parseSchedule({ ...saved, items: [requirement], item_id: roleFocus.role_id }));
});

test("从待安排点「安排」时默认排到今天，不用用户自己翻日历", () => {
  assert.equal(scheduleEditDate({ scheduled_date: null }, "2026-11-18"), "2026-11-18");
  assert.equal(scheduleEditDate({ scheduled_date: "2026-11-10" }, "2026-11-18"), "2026-11-18");
  assert.equal(scheduleEditDate({ scheduled_date: "2026-11-20" }, "2026-11-18"), "2026-11-20");
  assert.equal(scheduleEditDate({ scheduled_date: "2026-11-18" }, "2026-11-18"), "2026-11-18");
  assert.equal(scheduleEditDate({ scheduled_date: null }, "2026-11-18", "2026-11-19"), "2026-11-19");
  assert.equal(scheduleEditDate(undefined, "2026-11-18"), "");
});

test("编辑抽屉的保存按钮和标题用同一套叫法", () => {
  assert.equal(scheduleEditSaveLabel(true), "保存修改");
  assert.equal(scheduleEditSaveLabel(false), "添加练习");
  assert.equal(scheduleEditSaveLabel(true).includes("行动"), false);
});

test("没改动时保存按钮置灰并就地说明原因", () => {
  assert.equal(scheduleEditHint(true, 0), "还没有改动，改完再保存。");
  assert.equal(scheduleEditHint(true, 1), "");
  assert.equal(scheduleEditHint(false, 0), "");
});

test("schedule edits compare against the displayed title so priority-only stays priority-only", () => {
  const reportItem = {
    ...item,
    origin: "report" as const,
    title: "差距自查 · 原始标题",
    instructions: "练习：围绕项目整理回答。完成检查：说明实际结果。",
    source_task_id: "00000000-0000-0000-0000-000000000003",
    source_report_id: "00000000-0000-0000-0000-000000000004",
  };
  const unchanged = { title: editableTitle(reportItem), estimated_minutes: 60, priority: 1, scheduled_date: "2026-11-16" };
  assert.equal(scheduleEditChanges(reportItem, unchanged), null);
  assert.deepEqual(scheduleEditChanges(reportItem, { ...unchanged, priority: 2 }), { priority: 2 });
  assert.deepEqual(scheduleEditChanges(reportItem, { ...unchanged, title: "改过的行动" }), { title: "改过的行动" });
});

test("weekly capacity counts completed work on its local completion date", () => {
  const completed = { ...item, status: "completed" as const, completed_at: "2026-11-15T17:00:00Z", scheduled_date: "2026-11-18" };
  const skipped = { ...item, id: "00000000-0000-0000-0000-000000000002", status: "skipped" as const };
  const lastWeek = { ...completed, id: "00000000-0000-0000-0000-000000000003", completed_at: "2026-11-08T17:00:00Z" };
  assert.equal(scheduleWeekMinutes(parseSchedule({ ...saved, items: [completed, skipped, lastWeek] })), 60);
});

test("本周已排定不计早于今天仍未完成的条目", () => {
  const stale = { ...item, id: "00000000-0000-0000-0000-000000000004", status: "suggested" as const, scheduled_date: "2026-11-17", user_override: false };
  const upcoming = { ...item, id: "00000000-0000-0000-0000-000000000005", status: "suggested" as const, scheduled_date: "2026-11-19", user_override: false };
  const schedule = parseSchedule({ ...saved, today: "2026-11-18", items: [stale, upcoming] });
  assert.deepEqual(scheduleWeekItems(schedule).map((row) => row.scheduled_date), ["2026-11-19"]);
  assert.equal(scheduleWeekMinutes(schedule), 60);
});

test("requests preserve versions and never automatically retry writes", async () => {
  const prior = globalThis.fetch;
  const calls: { url: string; body: Record<string, unknown> | null }[] = [];
  const preview = { revision: 1, today: saved.today, availability, items: [item], preview_digest: "a".repeat(64), changes: [], unscheduled: [], conflicts: [] };
  globalThis.fetch = async (url, options) => {
    calls.push({ url: String(url), body: options?.body ? JSON.parse(String(options.body)) : null });
    return Response.json(String(url).endsWith("/preview") ? preview : saved);
  };
  try {
    await fetchSchedule();
    await addScheduleItem(1, { id, title: item.title, estimated_minutes: 60, priority: 1, scheduled_date: null });
    await changeScheduleItem(1, id, "complete", { completion_note: "复盘完成" });
    await applySchedule(await previewSchedule(1, availability));
    await importReportSchedule(1, id);
    await importReportItem(1, id, "gap_report", 2);
    await importRequirementItem(1, roleFocus.role_id, 3);
    assert.equal(calls.length, 8);
    assert.equal(calls[2]?.body?.action, "complete");
    assert.equal("role_focus" in (calls[3]?.body ?? {}), false);
    assert.equal(calls[4]?.body?.preview_digest, preview.preview_digest);
    assert.equal("role_focus" in (calls[4]?.body ?? {}), false);
    assert.equal(calls[5]?.body?.task_id, id);
    assert.deepEqual(calls[6]?.body, { expected_revision: 1, task_id: id, section_kind: "gap_report", requirement_line: 2 });
    assert.deepEqual(calls[7]?.body, { expected_revision: 1, role_id: roleFocus.role_id, requirement_line: 3, kind: "gap_report" });
    globalThis.fetch = async () => { calls.push({ url: "failure", body: null }); return new Response(null, { status: 409 }); };
    await assert.rejects(changeScheduleItem(1, id, "skip"), (e: unknown) => e instanceof ScheduleApiError && e.status === 409);
    assert.equal(calls.length, 9);
  } finally { globalThis.fetch = prior; }
});

test("role focus transport preserves the fixed preview binding through apply", async () => {
  const prior = globalThis.fetch;
  const focusedItem = {
    ...item,
    origin: "report" as const,
    source_task_id: "00000000-0000-0000-0000-000000000003",
    source_report_id: "00000000-0000-0000-0000-000000000004",
    focus: { role_id: roleFocus.role_id, requirement_sha256: "d".repeat(64) },
  };
  const preview = {
    revision: 1, today: saved.today, availability, items: [focusedItem],
    preview_digest: "a".repeat(64), changes: [], unscheduled: [], conflicts: [],
    focused_item_ids: [id], role_focus: roleFocus,
  };
  const bodies: Record<string, unknown>[] = [];
  globalThis.fetch = async (url, options) => {
    bodies.push(JSON.parse(String(options?.body)));
    return Response.json(String(url).endsWith("/preview") ? preview : saved);
  };
  try {
    const result = await previewSchedule(1, availability, roleFocus);
    assert.equal(result.items[0]?.focus?.role_id, roleFocus.role_id);
    assert.deepEqual(result.focused_item_ids, [id]);
    await applySchedule(result);
    assert.deepEqual(bodies[0]?.role_focus, roleFocus);
    assert.deepEqual(bodies[1]?.role_focus, roleFocus);
    globalThis.fetch = async () => Response.json({ ...preview, focused_item_ids: [] });
    assert.deepEqual((await previewSchedule(1, availability, roleFocus)).focused_item_ids, []);

    globalThis.fetch = async () => Response.json({
      ...preview,
      role_focus: { ...roleFocus, role_id: "not-a-uuid" },
    });
    await assert.rejects(previewSchedule(1, availability, roleFocus));
    globalThis.fetch = async () => Response.json({ ...preview, focused_item_ids: undefined });
    await assert.rejects(previewSchedule(1, availability, roleFocus));
    globalThis.fetch = async () => Response.json({
      ...preview,
      items: [item],
    });
    await assert.rejects(previewSchedule(1, availability, roleFocus));
  } finally { globalThis.fetch = prior; }
});

test("移出过的建议重新导入时不再整份计划解析失败", async () => {
  const prior = globalThis.fetch;
  /* item_id 指向视图外的记录时按视图内容丢掉它，避免整份计划解析失败。 */
  globalThis.fetch = async () => Response.json({ ...saved, imported_count: 0, item_id: "00000000-0000-0000-0000-000000000009" });
  try {
    const result = await importReportItem(1, id, "gap_report", 2);
    assert.equal(result.imported_count, 0);
    assert.equal(result.items.length, 1);
    assert.throws(() => parseSchedule({ ...saved, item_id: "00000000-0000-0000-0000-000000000009" }));
  } finally { globalThis.fetch = prior; }
});

test("移出后被同一报告复活的条数如实透传", async () => {
  const prior = globalThis.fetch;
  globalThis.fetch = async () => Response.json({ ...saved, imported_count: 1, restored_count: 1, item_id: id });
  try {
    const result = await importReportItem(1, id, "gap_report", 2);
    assert.equal(result.imported_count, 1);
    assert.equal(result.restored_count, 1);
    assert.throws(() => parseSchedule({ ...saved, restored_count: -1 }));
    assert.throws(() => parseSchedule({ ...saved, restored_count: 2 }));
  } finally { globalThis.fetch = prior; }
});

test("批量加入与撤销各提交一次，按修订号和练习 ID 保护并发变更", async () => {
  const original = globalThis.fetch;
  const requests: Request[] = [];
  const requirements = [{ role_id: roleFocus.role_id, requirement_sha256: "e".repeat(64), requirement_line: 2 }];
  try {
    globalThis.fetch = async (url, init) => { requests.push(new Request(url, init)); return Response.json(saved); };
    await importDiagnosticGaps(0, requirements);
    await removeScheduleItems(1, [id, id]);
    await assert.rejects(removeScheduleItems(1, []));
    assert.equal(requests.length, 2);
    assert.deepEqual(await requests[0]!.json(), { expected_revision: 0, requirements });
    assert.deepEqual(await requests[1]!.json(), { expected_revision: 1, item_ids: [id] });
    assert.throws(() => parseSchedule({ ...saved, items: [{ ...item, manual_role_id: 1 }] }));
    assert.throws(() => parseSchedule({ ...saved, items: [{ ...item, section_kind: "gap_report" }] }));
    assert.throws(() => parseSchedule({ ...saved, report_roles: { [id]: {} } }));
  } finally { globalThis.fetch = original; }
});
