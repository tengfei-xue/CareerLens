import assert from "node:assert/strict";
import test from "node:test";
import { ACTIVITY_LABELS, activityToggleLabel, matchesActivityFilter, parseTaskActivity, type TaskActivityEvent } from "./task-activity.ts";
import { fetchTaskActivity } from "./research-api.ts";

const task = "00000000-0000-4000-8000-000000000001";
const run = "00000000-0000-4000-8000-000000000002";
const item: TaskActivityEvent = { seq: 2, run_id: run, event_type: "running", created_at: "2026-11-16T12:00:00Z" };
const page = () => ({ task_id: task, current_run_id: run, items: [{ ...item }], next_before: 2 });
test("question lifecycle has clear labels without exposing answers", () => {
  for (const event_type of ["questions_pending", "answers_submitted"] as const) {
    const data = { ...page(), items: [{ ...item, event_type }] };
    assert.equal(parseTaskActivity(data, task).items[0].event_type, event_type);
    assert.ok(ACTIVITY_LABELS[event_type].includes(event_type === "questions_pending" ? "补充" : "继续执行"));
  }
});
test("activity parses only ordered payload-free records for the requested task", () => {
  assert.deepEqual(parseTaskActivity(page(), task), page());
  assert.deepEqual(parseTaskActivity({ ...page(), items: [], next_before: null }, task).items, []);
  for (const value of [
    { ...page(), task_id: run }, { ...page(), next_before: 1 }, { ...page(), payload: {} },
    { ...page(), items: [item, item] }, { ...page(), items: [{ ...item, seq: 0 }] },
    { ...page(), items: [{ ...item, seq: Number.MAX_SAFE_INTEGER + 1 }] },
    { ...page(), items: [{ ...item, event_type: "__proto__" }] },
    { ...page(), items: [{ ...item, event_type: "research_delivery_scheduled" }] },
    { ...page(), items: [{ ...item, event_type: "model_operation_state" }] },
    { ...page(), items: [{ ...item, payload: { private: "must reject" } }] },
    { ...page(), items: [{ ...item, created_at: "2026-11-16T12:00:00" }] },
    { ...page(), items: [{ ...item, run_id: "wrong" }] },
  ]) assert.throws(() => parseTaskActivity(value, task));
  assert.throws(() => parseTaskActivity(page(), task, 2));
  assert.equal(parseTaskActivity(page(), task, 3).items.length, 1);
});

test("activity GET is bounded and uses the server cursor", async () => {
  const original = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = async (url, init) => {
    calls.push(String(url));
    assert.equal(init?.cache, "no-store");
    return new Response(JSON.stringify(page()));
  };
  try {
    assert.equal((await fetchTaskActivity(task, 3)).items.length, 1);
    assert.equal(calls[0], `http://127.0.0.1:8000/v1/research-tasks/${task}/activity?limit=30&before=3`);
    await assert.rejects(fetchTaskActivity(task, -1));
    assert.equal(calls.length, 1);
  } finally { globalThis.fetch = original; }
});

test("activity filters use only persisted event types", () => {
  const event = (event_type: TaskActivityEvent["event_type"]): TaskActivityEvent => ({ ...item, event_type });
  assert.equal(matchesActivityFilter(event("plan_confirmed"), "plan"), true);
  assert.equal(matchesActivityFilter(event("running"), "plan"), false);
  assert.equal(matchesActivityFilter(event("answers_submitted"), "input"), true);
  assert.equal(matchesActivityFilter(event("retry_scheduled"), "execution"), true);
  assert.equal(matchesActivityFilter(event("partial"), "outcome"), true);
  assert.equal(matchesActivityFilter(item, "all"), true);
});

test("the disclosure label changes once the record list is open", () => {
  assert.equal(activityToggleLabel(false), "查看执行记录");
  assert.equal(activityToggleLabel(true), "收起执行记录");
  assert.notEqual(activityToggleLabel(false), activityToggleLabel(true));
});
