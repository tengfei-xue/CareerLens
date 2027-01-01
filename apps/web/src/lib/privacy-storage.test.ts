import assert from "node:assert/strict";
import { test } from "node:test";
import { clearLocalData, inspectLocalData, LOCAL_DATA_GROUPS } from "./privacy-storage.ts";

function store() {
  const values = new Map<string, string>();
  return { values, getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    removeItem: (key: string) => { values.delete(key); } };
}
test("browser cleanup removes only the requested draft keys including role handoff and session pointers", () => {
  const stores = { local: store(), session: store() };
  for (const group of LOCAL_DATA_GROUPS) for (const kind of ["local", "session"] as const) {
    for (const key of group[kind]) stores[kind].setItem(key, "fixture");
  }
  stores.local.setItem("unrelated", "keep"); stores.session.setItem("unrelated", "keep");
  stores.local.setItem("cr.workspace.role-board.v1", "legacy");
  assert.equal(inspectLocalData(stores).roles, "present");
  assert.equal(clearLocalData("roles", stores), true);
  assert.equal(inspectLocalData(stores).roles, "empty");
  assert.equal(stores.local.getItem("cr.workspace.role-board.v1"), null);
  assert.equal(inspectLocalData(stores).tasks, "present");
  assert.equal(clearLocalData("all", stores), true);
  assert.ok(Object.values(inspectLocalData(stores)).every((state) => state === "empty"));
  assert.equal(stores.local.getItem("unrelated"), "keep");
  assert.equal(stores.session.getItem("unrelated"), "keep");
});
test("blocked and silently failed browser storage never produce cleanup success", () => {
  const blocked = { getItem: () => { throw new Error("blocked"); }, setItem: () => {}, removeItem: () => {} };
  assert.equal(clearLocalData("profile", { local: blocked, session: null }), false);
  assert.equal(inspectLocalData({ local: blocked, session: null }).profile, "unavailable");
  assert.equal(clearLocalData("all", { local: null, session: null }), false);
  const ignored = { getItem: () => "still present", setItem: () => {}, removeItem: () => {} };
  assert.equal(clearLocalData("roles", { local: ignored, session: null }), false);
});
