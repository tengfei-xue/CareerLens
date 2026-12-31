import assert from "node:assert/strict";
import { test } from "node:test";
import {
  PREPARATION_KEY, addPreparationItem, clearPreparation, deletePreparationItem, readPreparation, togglePreparationItem,
} from "./preparation.ts";
import type { StorageLike } from "./workspace-store.ts";

function memoryStorage(seed: Record<string, string> = {}): StorageLike & { data: Record<string, string> } {
  const data: Record<string, string> = { ...seed };
  return {
    data,
    getItem: (key) => (key in data ? data[key]! : null),
    setItem: (key, value) => { data[key] = value; },
    removeItem: (key) => { delete data[key]; },
  };
}

test("adds preparation items and keeps unfinished ones on top", () => {
  const storage = memoryStorage();
  addPreparationItem("把岗位原文补完整", storage);
  const items = addPreparationItem("整理两条能说清楚的经历", storage);
  assert.equal(items.length, 2);
  assert.equal(items[0]!.text, "整理两条能说清楚的经历");

  const toggled = togglePreparationItem(items[0]!.id, storage);
  assert.equal(toggled.filter((item) => item.done).length, 1);
  assert.equal(toggled[0]!.done, false);
});

test("rejects empty or overlong preparation text", () => {
  const storage = memoryStorage();
  addPreparationItem("   ", storage);
  addPreparationItem("x".repeat(241), storage);
  assert.equal(storage.getItem(PREPARATION_KEY), null);
});

test("deletes and clears preparation items", () => {
  const storage = memoryStorage();
  addPreparationItem("第一件事", storage);
  const [second] = addPreparationItem("第二件事", storage);
  const afterDelete = deletePreparationItem(second!.id, storage);
  assert.deepEqual(afterDelete.map((item) => item.text), ["第一件事"]);
  assert.deepEqual(clearPreparation(storage), []);
});

test("tolerates corrupt preparation storage", () => {
  const storage = memoryStorage({ [PREPARATION_KEY]: "{oops" });
  assert.deepEqual(readPreparation(storage), []);
  assert.deepEqual(readPreparation(null), []);
});
