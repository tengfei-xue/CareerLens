import assert from "node:assert/strict";
import { test } from "node:test";
import { safeReturnPath } from "./return-path.ts";

test("返回地址只接受本站相对路径", () => {
  assert.equal(safeReturnPath("/roles/compare?roles=a,b"), "/roles/compare?roles=a,b");
  assert.equal(safeReturnPath("  /roles/compare  "), "/roles/compare");
  assert.equal(safeReturnPath("//evil.example/steal"), null);
  assert.equal(safeReturnPath("https://evil.example"), null);
  assert.equal(safeReturnPath("/\\evil.example"), null);
  assert.equal(safeReturnPath("roles/compare"), null);
  assert.equal(safeReturnPath("/roles\n/compare"), null);
  assert.equal(safeReturnPath(["/roles/compare"]), null);
  assert.equal(safeReturnPath(undefined), null);
});
