import { sessionFetch } from "./session-fetch.ts";

// A read that runs out our own clock is slow, not wrong: the server is still
// answering. One automatic retry keeps a slow database from turning a healthy
// page into a full-page failure the user has to clear by hand.
//
// Only our own timeout counts as "slow". An HTTP status, a malformed body or a
// caller cancel must surface at once with its original error intact, and a
// request that can write must never be replayed.
export type ReadRetryOptions = {
  timeoutMs?: number;
  attempts?: number;
  delayMs?: number;
  signal?: AbortSignal;
};

export const READ_TIMEOUT_MS = 8000;
export const READ_ATTEMPTS = 2;
export const READ_RETRY_DELAY_MS = 400;

const READ_METHODS = new Set(["GET", "HEAD"]);

function pause(ms: number): Promise<void> {
  return new Promise((resolve) => { setTimeout(resolve, ms); });
}

function timedOut(timeout: AbortSignal, cause: unknown): boolean {
  if (!timeout.aborted) return false;
  if (cause === timeout.reason) return true;
  return cause instanceof Error && cause.name === "TimeoutError";
}

export async function readWithRetry<T>(
  load: (signal: AbortSignal) => Promise<T>,
  { timeoutMs = READ_TIMEOUT_MS, attempts = READ_ATTEMPTS, delayMs = READ_RETRY_DELAY_MS, signal }: ReadRetryOptions = {},
): Promise<T> {
  if (!Number.isInteger(attempts) || attempts < 1) throw new Error("读取重试次数无效");
  for (let attempt = 1; ; attempt += 1) {
    const timeout = AbortSignal.timeout(timeoutMs);
    try {
      return await load(signal ? AbortSignal.any([signal, timeout]) : timeout);
    } catch (cause) {
      if (attempt >= attempts || signal?.aborted || !timedOut(timeout, cause)) throw cause;
      await pause(delayMs);
    }
  }
}

// Read paths that hand the Response back to the caller still need the clock,
// so the fetch itself goes through the same retry.
//
// A caller that passes its own signal owns the whole budget and the cancel
// semantics, so this adds neither a shorter clock nor a replay. A write keeps
// one attempt for the same reason.
export function readFetch(
  input: string,
  init: RequestInit = {},
  options: ReadRetryOptions = {},
): Promise<Response> {
  const { signal: callerSignal, ...rest } = init;
  if (callerSignal) return sessionFetch(input, { ...rest, signal: callerSignal });
  const readable = READ_METHODS.has((rest.method ?? "GET").toUpperCase());
  return readWithRetry(
    (attemptSignal) => sessionFetch(input, { ...rest, signal: attemptSignal }),
    {
      ...options,
      attempts: readable ? options.attempts ?? READ_ATTEMPTS : 1,
    },
  );
}
