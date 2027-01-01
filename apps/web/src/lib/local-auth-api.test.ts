import assert from "node:assert/strict";
import test from "node:test";

import { isValidUsername, passwordProblem } from "./local-auth-api.ts";

test("用户名与本地账户接口使用相同的字符范围和长度", () => {
  for (const name of ["  A.b  ", "user_2-3", "a".repeat(32)]) {
    assert.equal(isValidUsername(name), true);
  }
  for (const name of ["ab", "1abc", "-abc", "a b", "a".repeat(33)]) {
    assert.equal(isValidUsername(name), false);
  }
});

test("密码下限按 Unicode 码点计算，上限按 UTF-8 字节计算", () => {
  assert.ok(passwordProblem("🔵".repeat(7)));
  assert.equal(passwordProblem("🔵".repeat(8)), null);
  assert.equal(passwordProblem("🔵".repeat(64)), null);
  assert.ok(passwordProblem("🔵".repeat(64) + "a"));
});
