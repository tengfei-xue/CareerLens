import assert from "node:assert/strict";
import { test } from "node:test";
import {
  DEFAULT_CONTEXT_PRIVACY, DEFAULT_LEARNING_UPDATES, DEFAULT_PREFERENCES, DEFAULT_PREPARATION, DEFAULT_REMINDERS,
  fetchPreferences, fetchTaskReminders, formatPreferenceTime, PreferencesApiError, savePreferences,
  TaskRemindersApiError, taskReminderLink,
} from "./preferences-api.ts";

const reminders = { questions: true, results: true, interrupted: true };
const learningUpdates = { enabled: true, notify_new: true };
const saved = {
  ...DEFAULT_PREFERENCES, revision: 1, updated_at: "2026-11-16T08:00:00Z", reminders, learning_updates: learningUpdates,
  preparation: DEFAULT_PREPARATION, privacy: DEFAULT_CONTEXT_PRIVACY,
};
test("preferences read defaults and save only supported owner-independent fields", async () => {
  const original = globalThis.fetch;
  const calls: Request[] = [];
  globalThis.fetch = async (url, init) => {
    calls.push(new Request(url, init));
    assert.equal(init?.cache, "no-store");
    return Response.json(init?.method === "PUT" ? saved : { ...DEFAULT_PREFERENCES, revision: 0, updated_at: null });
  };
  try {
    const legacy = await fetchPreferences();
    assert.equal(legacy.revision, 0);
    assert.deepEqual(legacy.reminders, DEFAULT_REMINDERS);
    assert.deepEqual(legacy.learning_updates, DEFAULT_LEARNING_UPDATES);
    assert.deepEqual(legacy.preparation, DEFAULT_PREPARATION);
    assert.deepEqual(legacy.privacy, DEFAULT_CONTEXT_PRIVACY);
    assert.deepEqual(await savePreferences(0, DEFAULT_PREFERENCES), saved);
    assert.deepEqual(await savePreferences(0, DEFAULT_PREFERENCES, reminders), saved);
    assert.deepEqual(await savePreferences(0, DEFAULT_PREFERENCES, reminders, learningUpdates), saved);
    assert.equal(calls[0]!.url, "http://127.0.0.1:8000/v1/preferences");
    assert.deepEqual(await calls[1]!.json(), { expected_revision: 0, ...DEFAULT_PREFERENCES });
    assert.deepEqual(await calls[2]!.json(), { expected_revision: 0, ...DEFAULT_PREFERENCES, reminders });
    assert.deepEqual(await calls[3]!.json(), {
      expected_revision: 0, ...DEFAULT_PREFERENCES, reminders, learning_updates: learningUpdates,
    });
    const preparation = { ...DEFAULT_PREPARATION, feedback_tone: "strict" as const, daily_minutes: 45 as const, preferred_days: [1, 3, 5], global_note: "  追问结合项目  " };
    const privacy = { use_personal_background: false, use_saved_sources: true };
    await savePreferences(0, DEFAULT_PREFERENCES, reminders, learningUpdates, preparation, privacy);
    assert.deepEqual(await calls[4]!.json(), {
      expected_revision: 0, ...DEFAULT_PREFERENCES, reminders, learning_updates: learningUpdates,
      feedback_tone: "strict", daily_minutes: 45, preferred_days: [1, 3, 5], global_note: "追问结合项目",
      notify_report_done: false, notify_overdue: false,
      use_personal_background: false, use_saved_sources: true,
    });
    await assert.rejects(savePreferences(-1, DEFAULT_PREFERENCES));
    await assert.rejects(savePreferences(100001, DEFAULT_PREFERENCES));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, { ...reminders, results: 1 as unknown as boolean }));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, reminders, { enabled: false, notify_new: true }));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, reminders, { enabled: true, notify_new: 1 as unknown as boolean }));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, reminders, learningUpdates, { ...preparation, preferred_days: [] }));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, reminders, learningUpdates, { ...preparation, preferred_days: [1, 1] }));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, reminders, learningUpdates, { ...preparation, preferred_days: [0] }));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, reminders, learningUpdates, { ...preparation, daily_minutes: 20 as unknown as 15 }));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, reminders, learningUpdates, { ...preparation, global_note: "x".repeat(2001) }));
    await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES, reminders, learningUpdates, preparation, { ...privacy, use_saved_sources: 1 as unknown as boolean }));
    assert.equal(calls.length, 5);
  } finally { globalThis.fetch = original; }
});
test("malformed preferences and mismatched timestamps are never treated as defaults", async () => {
  const original = globalThis.fetch;
  try {
    for (const bad of [null, [], {}, { ...saved, revision: true }, { ...saved, revision: 0 },
      { ...saved, revision: 100002 }, { ...saved, updated_at: null }, { ...saved, updated_at: "yesterday" },
      { ...saved, updated_at: "2026-11-16T08:00:00" }, { ...saved, timezone: "invalid" },
      { ...saved, time_budget_seconds: 900 }, { ...saved, reminders: null },
      { ...saved, reminders: { ...reminders, questions: 1 } },
      { ...saved, learning_updates: null }, { ...saved, learning_updates: { enabled: false, notify_new: true } },
      { ...saved, learning_updates: { enabled: true, notify_new: 1 } },
      { ...saved, preparation: null }, { ...saved, preparation: { ...DEFAULT_PREPARATION, daily_minutes: 20 } },
      { ...saved, preparation: { ...DEFAULT_PREPARATION, preferred_days: [] } },
      { ...saved, preparation: { ...DEFAULT_PREPARATION, preferred_days: [1, 1] } },
      { ...saved, preparation: { ...DEFAULT_PREPARATION, global_note: "x".repeat(2001) } },
      { ...saved, privacy: null }, { ...saved, privacy: { use_personal_background: true, use_saved_sources: 1 } }]) {
      globalThis.fetch = async () => Response.json(bad);
      await assert.rejects(fetchPreferences());
    }
    for (const status of [409, 422, 503]) {
      let calls = 0;
      globalThis.fetch = async () => { ++calls; return new Response("private detail", { status }); };
      await assert.rejects(savePreferences(0, DEFAULT_PREFERENCES), (error: unknown) => {
        assert.ok(error instanceof PreferencesApiError);
        assert.equal(error.status, status);
        assert.ok(!error.message.includes("private"));
        return true;
      });
      assert.equal(calls, 1);
    }
  } finally { globalThis.fetch = original; }
});
test("task reminders are strict, owner-shaped rows and reject malformed or oversized lists", async () => {
  const original = globalThis.fetch;
  const taskId = "00000000-0000-4000-8000-000000000001";
  const item = { task_id: taskId, goal: "后端岗位面试准备", updated_at: "2026-11-16T08:00:00Z", kind: "questions" };
  const calls: Request[] = [];
  globalThis.fetch = async (url, init) => {
    const request = new Request(url, init);
    calls.push(request);
    return Response.json({ items: [item] });
  };
  try {
    assert.deepEqual(await fetchTaskReminders(), [item]);
    assert.equal(calls[0]!.url, "http://127.0.0.1:8000/v1/task-reminders");
    assert.equal(calls[0]!.cache, "no-store");
  } finally { globalThis.fetch = original; }

  try {
    for (const bad of [
      null, {}, { items: null }, { items: [{ ...item, kind: "unknown" }] },
      { items: [{ ...item, task_id: "../private" }] }, { items: [{ ...item, goal: " " }] },
      { items: Array.from({ length: 21 }, () => item) },
    ]) {
      globalThis.fetch = async () => Response.json(bad);
      await assert.rejects(fetchTaskReminders());
    }
    globalThis.fetch = async () => new Response("private detail", { status: 503 });
    await assert.rejects(fetchTaskReminders(), (error: unknown) => {
      assert.ok(error instanceof TaskRemindersApiError);
      assert.equal(error.status, 503);
      assert.ok(!error.message.includes("private"));
      return true;
    });
  } finally { globalThis.fetch = original; }
});
test("display dates honor the saved timezone and daylight saving time", () => {
  assert.match(formatPreferenceTime(saved.updated_at, "Asia/Shanghai"), /16:00/);
  assert.match(formatPreferenceTime(saved.updated_at, "UTC"), /08:00/);
  assert.match(formatPreferenceTime("2026-07-01T12:00:00Z", "America/New_York"), /08:00/);
  assert.match(formatPreferenceTime("2026-11-16T12:00:00Z", "America/New_York"), /07:00/);
  assert.equal(formatPreferenceTime(null, "UTC"), "—");
});

test("提醒按事件去重，报告直达详情，问题和中断回到执行页", () => {
  const item = { task_id: "abc", updated_at: "2026-12-21T01:00:00Z", kind: "results" as const, goal: "面试准备" };
  assert.equal(taskReminderLink(item).href, "/research/abc/report");
  assert.equal(taskReminderLink({ ...item, kind: "questions" }).href, "/research/abc");
  assert.equal(taskReminderLink({ ...item, kind: "interrupted" }).href, "/research/abc");
  assert.notEqual(taskReminderLink(item).key, taskReminderLink({ ...item, updated_at: "2026-12-22T01:00:00Z" }).key);
});
