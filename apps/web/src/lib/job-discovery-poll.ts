const DISCOVERY_BUDGET_MS = 800_000;
const MAX_CLOCK_SKEW_MS = 60_000;

export function discoveryPollDeadline(startedAt: string | null | undefined, now: number): number {
  const started = typeof startedAt === "string" ? Date.parse(startedAt) : Number.NaN;
  if (!Number.isFinite(started)) return now + DISCOVERY_BUDGET_MS;
  return Math.max(now, started + DISCOVERY_BUDGET_MS + MAX_CLOCK_SKEW_MS);
}

export type DiscoveryPollOutcome = "finished" | "timeout" | "cancelled";

type PolledRun = { status: string; started_at?: string | null };

const inProgress = (run: PolledRun) => run.status === "queued" || run.status === "running";

/** Polls one discovery run until it settles, the page deadline passes, or the caller goes inactive. */
export async function pollDiscoveryRun<T extends PolledRun>(options: {
  fetchRun: () => Promise<T>;
  onRun: (run: T) => void;
  isActive: () => boolean;
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}): Promise<DiscoveryPollOutcome> {
  const now = options.now ?? Date.now;
  const sleep = options.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)));
  const startedAt = now();
  let run = await options.fetchRun();
  if (!options.isActive()) return "cancelled";
  options.onRun(run);
  const deadline = discoveryPollDeadline(run.started_at, startedAt);
  while (inProgress(run)) {
    if (now() >= deadline) return "timeout";
    await sleep(now() - startedAt < 90_000 ? 3000 : 10000);
    if (!options.isActive()) return "cancelled";
    run = await options.fetchRun();
    if (!options.isActive()) return "cancelled";
    options.onRun(run);
  }
  return "finished";
}
