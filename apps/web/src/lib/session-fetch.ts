import { redirectToLogin } from "./login-redirect.ts";

export const SESSION_EXPIRED_EVENT = "careerlens:session-expired";

function requestPath(input: RequestInfo | URL): string {
  const raw = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  try {
    const base = typeof window !== "undefined" && typeof window.location?.origin === "string"
      ? window.location.origin
      : "http://localhost";
    return new URL(raw, base).pathname;
  } catch {
    return raw;
  }
}

/* 只有后端明确说「没登录」才跳转；网关抖动返回的 401 不该把人踢去登录页。 */
async function loginRequired(response: Response): Promise<boolean> {
  try {
    const body: unknown = await response.clone().json();
    if (!body || typeof body !== "object") return false;
    const error = (body as { error?: unknown }).error;
    if (!error || typeof error !== "object") return false;
    return (error as { code?: unknown }).code === "LOGIN_REQUIRED";
  } catch {
    return false;
  }
}

export async function sessionFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const response = await fetch(input, init);
  if (
    response.status === 401 &&
    typeof window !== "undefined" &&
    requestPath(input) !== "/v1/admin/access"
  ) {
    window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
    if (await loginRequired(response)) redirectToLogin();
  }
  return response;
}

export function subscribeSessionExpired(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(SESSION_EXPIRED_EVENT, listener);
  return () => window.removeEventListener(SESSION_EXPIRED_EVENT, listener);
}
