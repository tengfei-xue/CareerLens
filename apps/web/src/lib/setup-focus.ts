import { requirementCoverage, type RequirementCoverage } from "./role-coverage.ts";
import type { PreparationPlanReceipt, RequirementDecisionStatus, RolePreparationContext } from "./roles-api.ts";

export type SetupFocusItem = {
  line: number;
  text: string;
  coverage: RequirementCoverage;
  selfReport: RequirementDecisionStatus | null;
  mentioned: boolean;
};

/**
 * The requirements this preparation will cover, from the live role context.
 *
 * Self-reports are looked up by requirement line, not by array position: the
 * two lists come from different endpoints and nothing guarantees they are
 * returned in the same order or with the same length.
 */
export function setupFocusFromContext(context: RolePreparationContext): SetupFocusItem[] {
  const byLine = new Map((context.decisions ?? []).map((decision) => [decision.requirement_line, decision]));
  return context.comparison.requirements.map((item) => {
    const decision = byLine.get(item.line);
    return {
      line: item.line,
      text: item.text,
      coverage: requirementCoverage(item, decision),
      selfReport: decision?.status ?? null,
      mentioned: (item.skill_coverage ?? []).some((skill) => skill.mentioned),
    };
  });
}

/** The same list from a saved draft. The snapshot carries no per-skill coverage, so "partial" cannot be told apart from "covered" here. */
export function setupFocusFromReceipt(receipt: PreparationPlanReceipt): SetupFocusItem[] {
  return receipt.snapshot.preparation_focus.map((item) => {
    const selfReport = item.self_report_status ?? null;
    return {
      line: item.line,
      text: item.role_requirement,
      coverage: requirementCoverage({ status: item.status }, { status: selfReport }),
      selfReport,
      mentioned: false,
    };
  });
}

/** Still waiting for the user: the background does not fully account for the requirement and the user has not answered about it. */
export function setupFocusPending(items: readonly SetupFocusItem[]): SetupFocusItem[] {
  return items.filter((item) => item.coverage !== "covered" && item.coverage !== "unsure" && item.selfReport === null);
}
