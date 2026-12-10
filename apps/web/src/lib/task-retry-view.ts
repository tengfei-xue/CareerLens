export type RetryView = "hidden" | "notice" | "action";

/** A completed retry keeps only its result message; it must not offer the button again. */
export function retryView(retryAvailable: boolean, message: string | null): RetryView {
  if (retryAvailable) return "action";
  return message ? "notice" : "hidden";
}
