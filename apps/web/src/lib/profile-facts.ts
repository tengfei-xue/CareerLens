import type { ProfilePlan } from "./research-api.ts";

export type SubmittedFact = {
  taskId: string;
  goal: string;
  statement: string;
  evidence: string;
  excerpt: string | null;
  capturedAt: string;
};

/** Collect background facts the user actually submitted, newest plan first, de-duplicated by text. */
export function collectSubmittedFacts(plans: Array<{ plan: ProfilePlan; capturedAt: string }>): SubmittedFact[] {
  const seen = new Set<string>();
  const facts: SubmittedFact[] = [];
  for (const { plan, capturedAt } of plans) {
    const request = plan.snapshot.request;
    for (const fact of request.profile) {
      const statement = fact.statement.trim();
      if (!statement) continue;
      const key = statement.replace(/\s+/g, " ").toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      facts.push({
        taskId: plan.task_id,
        goal: request.goal,
        statement,
        evidence: fact.evidence_status,
        excerpt: fact.excerpt?.trim() || null,
        capturedAt,
      });
    }
  }
  return facts;
}

export function evidenceLabel(value: string): string {
  if (value === "self_reported") return "个人自述";
  if (value === "insufficient") return "证据不足";
  return "状态未识别";
}
