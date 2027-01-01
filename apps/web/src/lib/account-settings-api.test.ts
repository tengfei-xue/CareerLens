import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AccountSettingsApiError, changeAccountPassword, clearResearchHistory, deleteAccount,
  fetchAccountAvatarBlob, fetchAccountSettings, saveAccountProfile, uploadAccountAvatar,
} from "./account-settings-api.ts";

const ORIGIN = "http://127.0.0.1:8000";
const account = {
  display_name: "合成用户", has_avatar: false, email: "person@example.com",
  pending_email: null, email_verification_pending: false, revision: 3,
  updated_at: "2026-12-23T09:00:00+00:00", auth_method: "local",
  password_change_available: false,
};

function withFetch(handler: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response> | Response) {
  const original = globalThis.fetch;
  globalThis.fetch = async (input, init) => handler(input, init);
  return () => { globalThis.fetch = original; };
}

test("account reads and writes use the real endpoints and keep the server revision", async () => {
  const calls: Request[] = [];
  const restore = withFetch((input, init) => {
    const request = new Request(input, init);
    calls.push(request);
    return Response.json({ ...account, revision: 4, display_name: "新昵称" });
  });
  try {
    assert.deepEqual(await fetchAccountSettings(), { ...account, revision: 4, display_name: "新昵称" });
    assert.equal(calls[0]!.url, ORIGIN + "/v1/settings/account");
    assert.equal(calls[0]!.method, "GET");

    assert.equal((await saveAccountProfile("新昵称", 3)).display_name, "新昵称");
    assert.equal(calls[1]!.method, "PUT");
    assert.deepEqual(await calls[1]!.json(), { display_name: "新昵称", expected_revision: 3 });
  } finally { restore(); }
});

test("a write without auth_method is rejected instead of guessed", async () => {
  const restore = withFetch(() => Response.json({ ...account, auth_method: undefined }));
  try {
    await assert.rejects(
      saveAccountProfile("新昵称", 3),
      (cause: unknown) => cause instanceof AccountSettingsApiError && cause.code === "INVALID_ACCOUNT",
    );
  } finally { restore(); }
});

test("local session accounts are accepted as a server-declared auth method", async () => {
  const restore = withFetch(() => Response.json({ ...account, auth_method: "local" }));
  try {
    assert.equal((await fetchAccountSettings()).auth_method, "local");
  } finally { restore(); }
});

test("server fields the client no longer uses are never copied into the view", async () => {
  const restore = withFetch(() => Response.json({ ...account, email_verification_available: false }));
  try {
    assert.equal("email_verification_available" in await fetchAccountSettings(), false);
  } finally { restore(); }
});

test("the password change mode stays optional and is only read from the server", async () => {
  let restore = withFetch(() => Response.json({ ...account }));
  try {
    assert.equal("password_change_mode" in await fetchAccountSettings(), false);
  } finally { restore(); }

    for (const mode of ["not_configured", "local"] as const) {
    restore = withFetch(() => Response.json({ ...account, password_change_mode: mode }));
    try {
      assert.equal((await fetchAccountSettings()).password_change_mode, mode);
    } finally { restore(); }
  }

  restore = withFetch(() => Response.json({ ...account, password_change_mode: "maybe" }));
  try {
    assert.equal("password_change_mode" in await fetchAccountSettings(), false);
  } finally { restore(); }
});

test("server failures surface their human message and code, never a silent success", async () => {
  const restore = withFetch(() => Response.json(
    { error: { code: "ACCOUNT_REVISION_CONFLICT", message: "账户设置已在其他位置更新" } },
    { status: 503 },
  ));
  try {
    await assert.rejects(saveAccountProfile("新昵称", 3), (cause: unknown) => {
      assert.ok(cause instanceof AccountSettingsApiError);
      assert.equal(cause.status, 503);
      assert.equal(cause.code, "ACCOUNT_REVISION_CONFLICT");
      assert.equal(cause.message, "账户设置已在其他位置更新");
      return true;
    });
  } finally { restore(); }
});

test("a committed password change can require a new login", async () => {
  const restore = withFetch(() => Response.json({ ...account, session_created: false }));
  try {
    const result = await changeAccountPassword("old-value", "New-Password-2026!");
    assert.equal(result.session_created, false);
  } finally { restore(); }
});

test("password change reports the server refusal instead of pretending to succeed", async () => {
  const restore = withFetch(() => Response.json(
    { error: { code: "PASSWORD_MANAGED_BY_IDENTITY_PROVIDER", message: "当前登录密码由组织身份服务管理，请在该服务中修改" } },
    { status: 409 },
  ));
  try {
    await assert.rejects(
      changeAccountPassword("old-value", "New-Password-2026!"),
      (cause: unknown) => cause instanceof AccountSettingsApiError && cause.status === 409,
    );
  } finally { restore(); }
});

test("avatar upload posts the file as multipart and a missing avatar reads as null", async () => {
  let restore = withFetch((input, init) => {
    const request = new Request(input, init);
    assert.equal(request.url, ORIGIN + "/v1/settings/account/avatar");
    assert.equal(request.method, "POST");
    assert.ok(request.headers.get("content-type")?.startsWith("multipart/form-data"));
    return Response.json({ ...account, has_avatar: true });
  });
  try {
    assert.equal((await uploadAccountAvatar(new File([new Uint8Array([1, 2, 3])], "a.png", { type: "image/png" }))).has_avatar, true);
  } finally { restore(); }

  restore = withFetch(() => new Response(null, { status: 404 }));
  try { assert.equal(await fetchAccountAvatarBlob(), null); }
  finally { restore(); }
});

test("clear history and account deletion require completed server results", async () => {
  let restore = withFetch(() => Response.json({ state: "completed", tasks: 2, reports: 1, preparation_drafts: 0, schedules: 3 }));
  try {
    assert.deepEqual(await clearResearchHistory(), { state: "completed", tasks: 2, reports: 1, preparation_drafts: 0, schedules: 3 });
  } finally { restore(); }

  for (const body of [
    { state: "started", tasks: 0, reports: 0, preparation_drafts: 0, schedules: 0 },
    { state: "completed", tasks: -1, reports: 0, preparation_drafts: 0, schedules: 0 },
    { state: "completed", tasks: 0, reports: 0, preparation_drafts: 0 },
  ]) {
    restore = withFetch(() => Response.json(body));
    try {
      await assert.rejects(
        clearResearchHistory(),
        (cause: unknown) => cause instanceof AccountSettingsApiError && cause.code === "INVALID_CLEAR_RESULT",
      );
    } finally { restore(); }
  }

  const calls: Request[] = [];
  restore = withFetch((input, init) => {
    calls.push(new Request(input, init));
    return Response.json({ state: "deleted", workspaces_erased: 1 });
  });
  try {
    assert.deepEqual(await deleteAccount(), { state: "deleted", workspaces_erased: 1 });
    assert.equal(calls[0]!.method, "DELETE");
    assert.deepEqual(await calls[0]!.json(), { confirmation: "DELETE" });
  } finally { restore(); }
});
