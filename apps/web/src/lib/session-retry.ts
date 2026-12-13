// OIDC login finishes with a redirect, and the first client request can race
// the browser committing the session cookie. Retry exactly once on 401 so a
// fresh account lands on its workspace instead of a permanent error banner.
export async function retryAfterSessionRace<T>(
  load: () => Promise<T>,
  delayMs = 500,
): Promise<T> {
  try {
    return await load();
  } catch (cause) {
    if (
      typeof cause !== "object" ||
      cause === null ||
      !("status" in cause) ||
      (cause as { status?: unknown }).status !== 401
    ) {
      throw cause;
    }
    await new Promise((resolve) => setTimeout(resolve, delayMs));
    return load();
  }
}
