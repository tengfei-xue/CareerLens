import { API_CREDENTIALS, API_ORIGIN as ORIGIN } from "./api-credentials.ts";
import { readFetch } from "./read-retry.ts";
import { sessionFetch } from "./session-fetch.ts";

export type AuthMethod = "oidc" | "controlled_local";

export type PasswordChangeMode = "oidc_managed" | "not_configured" | "local";

/* 后端对读、昵称、头像、邮箱各接口都回传同一份视图：auth_method 由部署决定，
   password_change_available 由服务端给出。 */
export type AccountSettings = {
  display_name: string;
  has_avatar: boolean;
  email: string | null;
  pending_email: string | null;
  email_verification_pending: boolean;
  /* 后端尚未返回发信能力；缺失表示未知，前端不得据此禁用或放行。 */
  email_verification_available?: boolean;
  revision: number;
  updated_at: string | null;
  auth_method: AuthMethod;
  /* 后端给出改密能力口径；缺失表示未知，前端只在明确为 local 时才渲染改密入口。 */
  password_change_mode?: PasswordChangeMode;
  password_change_available: boolean;
};

export type ClearHistoryResult = {
  state: "completed";
  tasks: number;
  reports: number;
  preparation_drafts: number;
  schedules: number;
};

export type DeleteAccountResult = {
  state: "deleted";
  workspaces_erased: number;
};

export class AccountSettingsApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code = "", message = "账户设置请求未完成") {
    super(message);
    this.name = "AccountSettingsApiError";
    this.status = status;
    this.code = code;
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

async function fail(response: Response): Promise<AccountSettingsApiError> {
  let code = "";
  let message = "账户设置请求未完成";
  try {
    const data: unknown = await response.json();
    if (object(data) && object(data.error)) {
      if (typeof data.error.code === "string" && /^[A-Z_]{1,80}$/.test(data.error.code)) code = data.error.code;
      /* 后端已把错误码翻成人话，直接透出。 */
      if (typeof data.error.message === "string" && data.error.message.trim()) message = data.error.message;
    }
  } catch { /* 非 JSON 响应退回状态码。 */ }
  return new AccountSettingsApiError(response.status, code, message);
}

async function send(path: string, init: RequestInit, timeoutMs = 20000): Promise<Response> {
  const response = await sessionFetch(ORIGIN + path, {
    cache: "no-store", credentials: API_CREDENTIALS, signal: AbortSignal.timeout(timeoutMs), ...init,
  });
  if (!response.ok) throw await fail(response);
  return response;
}

function parseAccount(value: unknown): AccountSettings {
  if (!object(value) || typeof value.display_name !== "string" ||
      typeof value.has_avatar !== "boolean" || !Number.isSafeInteger(value.revision) ||
      (value.auth_method !== "oidc" && value.auth_method !== "controlled_local")) {
    throw new AccountSettingsApiError(0, "INVALID_ACCOUNT", "账户设置数据格式无法识别");
  }
  return {
    display_name: value.display_name,
    has_avatar: value.has_avatar,
    email: typeof value.email === "string" ? value.email : null,
    pending_email: typeof value.pending_email === "string" ? value.pending_email : null,
    email_verification_pending: value.email_verification_pending === true,
    ...(typeof value.email_verification_available === "boolean"
      ? { email_verification_available: value.email_verification_available }
      : {}),
    revision: value.revision as number,
    updated_at: typeof value.updated_at === "string" ? value.updated_at : null,
    auth_method: value.auth_method,
    ...(value.password_change_mode === "oidc_managed" || value.password_change_mode === "not_configured" ||
        value.password_change_mode === "local"
      ? { password_change_mode: value.password_change_mode }
      : {}),
    password_change_available: value.password_change_available === true,
  };
}

export async function fetchAccountSettings(): Promise<AccountSettings> {
  const response = await readFetch(ORIGIN + "/v1/settings/account", {
    cache: "no-store", credentials: API_CREDENTIALS,
  });
  if (!response.ok) throw await fail(response);
  return parseAccount(await response.json());
}

export async function saveAccountProfile(displayName: string, expectedRevision: number): Promise<AccountSettings> {
  const response = await send("/v1/settings/account", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ display_name: displayName, expected_revision: expectedRevision }),
  });
  return parseAccount(await response.json());
}

export async function uploadAccountAvatar(file: File): Promise<AccountSettings> {
  const form = new FormData();
  form.append("file", file);
  const response = await send("/v1/settings/account/avatar", { method: "POST", body: form }, 40000);
  return parseAccount(await response.json());
}

/* 头像按字节带 ETag 直接读取，不走 JSON 解析；带上凭据后用 blob 渲染。 */
export async function fetchAccountAvatarBlob(): Promise<Blob | null> {
  const response = await sessionFetch(ORIGIN + "/v1/settings/account/avatar", {
    cache: "no-store", credentials: API_CREDENTIALS, signal: AbortSignal.timeout(15000),
  });
  if (response.status === 404) return null;
  if (!response.ok) throw await fail(response);
  return response.blob();
}

/* 第一步只发验证码：返回的是账户视图加一句回执话术，验证码本身只进邮件。 */
export async function requestEmailChange(email: string): Promise<AccountSettings & { message: string }> {
  const response = await send("/v1/settings/account/email/change", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  const data: unknown = await response.json();
  if (!object(data) || typeof data.message !== "string" || !data.message.trim()) {
    throw new AccountSettingsApiError(0, "INVALID_EMAIL_RECEIPT", "验证码发送结果格式无法识别");
  }
  return {
    ...parseAccount(data),
    message: data.message,
  };
}

export async function verifyEmailChange(email: string, code: string): Promise<AccountSettings> {
  const response = await send("/v1/settings/account/email/verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, code }),
  });
  return parseAccount(await response.json());
}

/* 后端目前对两种登录方式都明确拒绝改密码（409 并给出原因），前端如实展示原因；
   接口放开后这里照常返回更新后的账户视图。 */
export async function changeAccountPassword(
  currentPassword: string,
  newPassword: string,
): Promise<AccountSettings> {
  const response = await send("/v1/settings/account/password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
  return parseAccount(await response.json());
}

export async function clearResearchHistory(): Promise<ClearHistoryResult> {
  const response = await send("/v1/settings/privacy/clear-history", { method: "POST" }, 30000);
  const data: unknown = await response.json();
  if (!object(data) || data.state !== "completed" ||
      !["tasks", "reports", "preparation_drafts", "schedules"].every(
        (key) => Number.isSafeInteger(data[key]) && (data[key] as number) >= 0,
      )) {
    throw new AccountSettingsApiError(0, "INVALID_CLEAR_RESULT", "清空结果格式无法识别");
  }
  return {
    state: "completed",
    tasks: data.tasks as number,
    reports: data.reports as number,
    preparation_drafts: data.preparation_drafts as number,
    schedules: data.schedules as number,
  };
}

export async function deleteAccount(): Promise<DeleteAccountResult> {
  const response = await send("/v1/settings/account", {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirmation: "DELETE" }),
  }, 90000);
  const data: unknown = await response.json();
  if (!object(data) || data.state !== "deleted" || !Number.isSafeInteger(data.workspaces_erased)) {
    throw new AccountSettingsApiError(0, "INVALID_DELETE_RESULT", "注销结果格式无法识别");
  }
  return { state: "deleted", workspaces_erased: data.workspaces_erased as number };
}
