export class SettingsApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

// Only actionable domain errors are safe to display verbatim.
export function settingsErrorMessage(cause: unknown, fallback: string): string {
  if (cause instanceof SettingsApiError) {
    if (cause.status >= 500 || cause.status === 0 ||
        cause.code === "INVALID_REQUEST" || cause.code === "HTTP_ERROR") return fallback;
    return cause.message;
  }
  if (cause instanceof Error && cause.name === "TimeoutError") return "请求超时，请检查连接后重试。";
  return fallback;
}
