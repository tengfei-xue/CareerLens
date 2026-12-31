import assert from "node:assert/strict";
import test from "node:test";
import { appendMemoryProfile } from "./memory-profile.ts";

const fact = { statement: "synthetic", excerpt: null, evidence_status: "self_reported" as const };
test("Memory selection preserves manual edits and makes independent plain copies", () => {
  const partial = { ...fact, statement: "", excerpt: "unfinished manual excerpt" };
  const result = appendMemoryProfile([{ ...fact, statement: "manual" }, partial], [{ ...fact, id: "ignored" } as typeof fact]);
  assert.deepEqual(result.slice(0, 2), [{ ...fact, statement: "manual" }, partial]);
  assert.deepEqual(result[2], fact);
  result[2].statement = "edited locally";
  assert.equal(fact.statement, "synthetic");
  assert.deepEqual(appendMemoryProfile([{ ...fact, statement: "" }], [fact]), [fact]);
});
test("Memory selection cannot silently truncate manual facts or exceed input limit", () => {
  assert.equal(appendMemoryProfile(Array(11).fill(fact), [fact]).length, 12);
  assert.throws(() => appendMemoryProfile(Array(12).fill(fact), [fact]), /12/);
  assert.throws(() => appendMemoryProfile([], Array(6).fill(fact)));
  assert.throws(() => appendMemoryProfile([fact], []));
});
