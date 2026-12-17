// Browser and platform errors reach the UI in English ("signal timed out",
// "Failed to fetch", "The user aborted a request"). Those strings are meant
// for developers; showing them to a user who just waited eight seconds tells
// them nothing about what to do next.
//
// Everything we raise ourselves — the API error classes, their Chinese
// messages — is already written for a person, so it passes through untouched.
// Only platform-generated failures are translated.

const NETWORK_HINT = "网络连接中断，请检查网络后重试。";
const TIMEOUT_HINT = "服务器响应超时，请稍后重试。";
const ABORT_HINT = "操作已取消。";
const UNKNOWN_HINT = "暂时无法完成这次操作，请稍后重试。";

function name(error: unknown): string {
  return error instanceof Error ? error.name : "";
}

function isTimeout(error: unknown): boolean {
  if (name(error) === "TimeoutError") return true;
  // Safari and older engines report the timeout as a plain AbortError.
  return name(error) === "AbortError" && /timed?\s*out/i.test(error instanceof Error ? error.message : "");
}

function isAbort(error: unknown): boolean {
  return name(error) === "AbortError";
}

function isNetwork(error: unknown): boolean {
  return error instanceof TypeError || name(error) === "NetworkError";
}

/**
 * Turns a thrown value into a sentence a user can act on.
 *
 * `fallback` is used only when the error carries no message of our own.
 */
export function readableError(error: unknown, fallback = UNKNOWN_HINT): string {
  if (isTimeout(error)) return TIMEOUT_HINT;
  if (isAbort(error)) return ABORT_HINT;
  if (isNetwork(error)) return NETWORK_HINT;
  if (error instanceof Error && error.message.trim()) return error.message;
  return fallback;
}
