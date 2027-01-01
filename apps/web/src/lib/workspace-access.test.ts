import assert from "node:assert/strict";
import test from "node:test";
import { confirmWorkspaceAccess, readWorkspaceAccess, resetWorkspaceAccess } from "./workspace-access.ts";
import type { OperationsAccess } from "./operations-api.ts";

const access = (allowed: boolean): OperationsAccess => ({ allowed, scope: "current_workspace", identity_mode: "local" });
const defer = () => {
  let resolve!: (value: OperationsAccess) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<OperationsAccess>((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
};

test("同时发起的登录检查只发出一个请求", async () => {
  resetWorkspaceAccess();
  const gate = defer();
  let calls = 0;
  const request = () => { calls += 1; return gate.promise; };
  const first = confirmWorkspaceAccess(request);
  const second = confirmWorkspaceAccess(request);
  gate.resolve(access(true));
  assert.deepEqual(await first, access(true));
  assert.deepEqual(await second, access(true));
  assert.equal(calls, 1);
});

test("刚确认过的登录状态直接复用，不再问后端", async () => {
  resetWorkspaceAccess();
  let calls = 0;
  const request = async () => { calls += 1; return access(true); };
  await confirmWorkspaceAccess(request);
  assert.deepEqual(await confirmWorkspaceAccess(request), access(true));
  assert.equal(calls, 1);
  resetWorkspaceAccess();
  await confirmWorkspaceAccess(request);
  assert.equal(calls, 2);
});

test("失败的检查作废旧结果，下一次重新确认", async () => {
  resetWorkspaceAccess();
  let calls = 0;
  const request = async () => {
    calls += 1;
    if (calls === 1) throw Object.assign(new Error("unauthorized"), { status: 401 });
    return access(true);
  };
  await assert.rejects(confirmWorkspaceAccess(request));
  assert.deepEqual(await confirmWorkspaceAccess(request), access(true));
  assert.equal(calls, 2);
});

test("切换账户后，旧请求成功或失败都不会改写新账户的权限缓存", async () => {
  for (const succeeds of [true, false]) {
    resetWorkspaceAccess();
    const old = defer();
    const pending = confirmWorkspaceAccess(() => old.promise);
    resetWorkspaceAccess();
    await confirmWorkspaceAccess(async () => access(false));
    if (succeeds) {
      old.resolve(access(true));
      await pending;
    } else {
      old.reject(new Error("expired"));
      await assert.rejects(pending);
    }
    assert.deepEqual(readWorkspaceAccess(), access(false));
  }
  resetWorkspaceAccess();
});
