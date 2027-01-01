import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";

export type AuthCaptcha = { captcha_id: string; image: string };

export function isValidUsername(value: string): boolean {
  return /^[a-z][a-z0-9_.-]{2,31}$/.test(value.trim().toLowerCase());
}

export function passwordProblem(value: string): string | null {
  if (Array.from(value).length < 8) return "密码长度至少为 8 位";
  if (new TextEncoder().encode(value).length > 256) return "密码不能超过 256 字节";
  return null;
}

export type AuthRecoveryResult = {
  username: string;
  recovery_code: string;
  message: string;
};

type RegistrationResult = AuthRecoveryResult & { session_created?: boolean };

export type AuthApiError = {
  status: number;
  code: string;
  message: string;
  captchaRequired: boolean;
};

type ErrorBody = {
  error?: { code?: unknown; message?: unknown };
  captcha_required?: unknown;
};

export function isAuthApiError(value: unknown): value is AuthApiError {
  return Boolean(value) && typeof value === "object" && "status" in (value as object) && "code" in (value as object);
}

async function authRequest(path: string, body: Record<string, unknown>): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(API_ORIGIN + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: API_CREDENTIALS,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(15000),
      body: JSON.stringify(body),
    });
  } catch {
    throw new AuthApiFailure(0, "NETWORK", "网络连接失败，请稍后重试", false);
  }
  if (response.ok) return response.json();
  let code = "UNKNOWN";
  let message = "请求未完成，请稍后重试";
  let captchaRequired = false;
  try {
    const payload = (await response.json()) as ErrorBody;
    if (typeof payload.error?.code === "string") code = payload.error.code;
    if (typeof payload.error?.message === "string") message = payload.error.message;
    if (payload.captcha_required === true) captchaRequired = true;
  } catch { /* 非 JSON 错误体走默认文案 */ }
  throw new AuthApiFailure(response.status, code, message, captchaRequired);
}

export class AuthApiFailure extends Error implements AuthApiError {
  readonly status: number;
  readonly code: string;
  readonly captchaRequired: boolean;
  constructor(status: number, code: string, message: string, captchaRequired: boolean) {
    super(message);
    this.status = status;
    this.code = code;
    this.captchaRequired = captchaRequired;
  }
}

export async function fetchAuthCaptcha(): Promise<AuthCaptcha> {
  const response = await fetch(API_ORIGIN + "/v1/auth/captcha", {
    credentials: API_CREDENTIALS,
    cache: "no-store",
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new AuthApiFailure(response.status, "CAPTCHA", "验证码加载失败", false);
  const body = (await response.json()) as { captcha_id?: unknown; image?: unknown };
  if (typeof body.captcha_id !== "string" || typeof body.image !== "string") {
    throw new AuthApiFailure(response.status, "CAPTCHA", "验证码加载失败", false);
  }
  return { captcha_id: body.captcha_id, image: body.image };
}

export async function loginAccount(input: {
  username: string; password: string; remember_me: boolean;
  captcha_id?: string; captcha_code?: string;
}): Promise<void> {
  await authRequest("/v1/auth/login", input);
}

export async function registerAccount(input: {
  username: string; password: string; captcha_id: string; captcha_code: string;
}): Promise<RegistrationResult> {
  return authRequest("/v1/auth/register", input) as Promise<RegistrationResult>;
}

export async function recoverPassword(input: {
  username: string; recovery_code: string; new_password: string;
  captcha_id: string; captcha_code: string;
}): Promise<AuthRecoveryResult> {
  return authRequest("/v1/auth/recover-password", input) as Promise<AuthRecoveryResult>;
}
