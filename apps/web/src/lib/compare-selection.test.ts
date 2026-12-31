import assert from "node:assert/strict";
import { test } from "node:test";
import { compareSelectionSearch, readCompareSelection } from "./compare-selection.ts";

const A = "1015dcae-e1fd-477c-ae76-5db7cd99db96";
const B = "975ec83b-eba8-44ed-8fae-29c4b8724804";
const C = "00000000-0000-4000-8000-000000000009";
const D = "00000000-0000-4000-8000-00000000000a";

test("对比选择读写地址栏", () => {
  assert.deepEqual(readCompareSelection("?roles=" + A + "," + B), [A, B]);
  assert.deepEqual(readCompareSelection("?roles=" + A + "," + A.toUpperCase()), [A]);
  assert.deepEqual(readCompareSelection("?roles=" + A + ",not-an-id"), [A]);
  assert.deepEqual(readCompareSelection("?roles=" + [A, B, C, D].join(",")), [A, B, C]);
  assert.deepEqual(readCompareSelection("?roles="), []);
  assert.deepEqual(readCompareSelection(""), []);
  assert.equal(compareSelectionSearch([A, B]), "?roles=" + A + "%2C" + B);
  assert.equal(compareSelectionSearch([]), "");
  assert.equal(compareSelectionSearch([A, B, C, D]), "?roles=" + A + "%2C" + B + "%2C" + C);
});
