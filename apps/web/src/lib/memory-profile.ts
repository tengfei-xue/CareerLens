import type { ProfileFact } from "./research-api.ts";

// Preserve manually entered content, including unfinished excerpts.
export function appendMemoryProfile(current: ProfileFact[], copied: ProfileFact[]): ProfileFact[] {
  const retained = current.filter((fact) => fact.statement.trim() || fact.excerpt?.trim());
  if (!copied.length || copied.length > 5 || retained.length + copied.length > 12) {
    throw new Error("复制后最多保留 12 条事实。请先减少所选资料或手工事实。");
  }
  return [...retained, ...copied.map(({ statement, excerpt, evidence_status }) => ({ statement, excerpt, evidence_status }))];
}
