const DISCOVERY_BUDGET_MS = 800_000;
const MAX_CLOCK_SKEW_MS = 60_000;

export function discoveryPollDeadline(startedAt: string | null | undefined, now: number): number {
  const started = typeof startedAt === "string" ? Date.parse(startedAt) : Number.NaN;
  if (!Number.isFinite(started)) return now + DISCOVERY_BUDGET_MS;
  return Math.max(now, started + DISCOVERY_BUDGET_MS + MAX_CLOCK_SKEW_MS);
}
