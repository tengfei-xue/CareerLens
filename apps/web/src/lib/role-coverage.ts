import type { RoleRequirement, RoleRequirementDecision } from "./roles-api.ts";

/**
 * How much of one requirement the user's background accounts for.
 *
 * The page header, the per-line status dot and the right-hand to-do list all
 * read this one classification. They used to count separately, so the header
 * could say "4 to supplement" while the to-do list said "5" for the same
 * eight requirements.
 */
export type RequirementCoverage = "covered" | "partial" | "unsure" | "missing";

type CoverageInput = Pick<RoleRequirement, "status" | "skill_coverage">;
type DecisionInput = Pick<RoleRequirementDecision, "status"> | null | undefined;
type SelfReport = RoleRequirementDecision["status"];

function unmentionedSkills(item: CoverageInput): string[] {
  return (item.skill_coverage ?? []).filter((skill) => !skill.mentioned).map((skill) => skill.name);
}

/** A requirement the user has already answered about takes the answer over the background match. */
export function requirementCoverage(item: CoverageInput, decision: DecisionInput): RequirementCoverage {
  const status = decision?.status ?? null;
  if (status === "has_experience") return "covered";
  if (status === "no_experience") return "missing";
  if (status === "unsure") return "unsure";
  if (item.status === "related_background") return unmentionedSkills(item).length ? "partial" : "covered";
  return "missing";
}

export function coverageCounts(
  requirements: readonly RoleRequirement[],
  decisions: readonly RoleRequirementDecision[] | null | undefined,
): Record<RequirementCoverage, number> {
  const byLine = new Map((decisions ?? []).map((decision) => [decision.requirement_line, decision]));
  const counts: Record<RequirementCoverage, number> = { covered: 0, partial: 0, unsure: 0, missing: 0 };
  for (const item of requirements) counts[requirementCoverage(item, byLine.get(item.line))] += 1;
  return counts;
}

/**
 * The one wording for a requirement's coverage state. The role page and the
 * preparation setup list the same requirements; naming the same state
 * differently on each page makes the two look like they disagree.
 */
export function coverageLabel(coverage: RequirementCoverage, selfReport: SelfReport, mentioned = false): string {
  if (selfReport === "has_experience") return "你确认有相关经历";
  if (selfReport === "no_experience") return "你标记为暂未做过";
  if (selfReport === "unsure") return "你标记为暂不确定";
  if (coverage === "partial") return "个人背景只提到一部分";
  if (coverage === "covered") return "经历有对应";
  return mentioned ? "经历里提过，但没对上具体经历" : "个人背景暂未提及";
}

export type RoleFocusItem = { line: number; action: string; detail?: string };

/**
 * Lines the user still has something to do about, with the reason. The text
 * names what to do, not the requirement itself: the requirement is already
 * listed under the same line number in the left column.
 */
export function roleFocusItems(
  requirements: readonly RoleRequirement[],
  decisions: readonly RoleRequirementDecision[] | null | undefined,
): RoleFocusItem[] {
  const byLine = new Map((decisions ?? []).map((decision) => [decision.requirement_line, decision]));
  return requirements.flatMap((item) => {
    const decision = byLine.get(item.line);
    const coverage = requirementCoverage(item, decision);
    if (coverage === "covered") return [];
    const status = decision?.status ?? null;
    if (status === "no_experience") return [{ line: item.line, action: "标为暂未做过，可以先练" }];
    const unmentioned = unmentionedSkills(item);
    if (unmentioned.length) return [{ line: item.line, action: "背景里还没提到", detail: unmentioned.join("、") }];
    if (status === "unsure") return [{ line: item.line, action: "你标为暂不确定，可以再核对" }];
    const mentioned = (item.skill_coverage ?? []).some((skill) => skill.mentioned);
    if (coverage === "missing" && mentioned) return [{ line: item.line, action: "还没对上具体经历" }];
    return [{ line: item.line, action: "背景里还没提到" }];
  });
}
