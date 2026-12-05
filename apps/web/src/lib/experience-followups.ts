import type { ResearchReport } from "./research-api";

export const EXPERIENCE_FOLLOWUP_PREFIX = "经历追问：";

export function experienceFollowupsAvailable(report: ResearchReport): boolean {
  const preparation = report.body_json.preparation;
  if (report.body_json.adapter !== "deepseek-strict-preparation-report-v5" || !preparation || !report.role_id) return false;
  return preparation.sections[0]?.items.some((item) =>
    item.answer_status === "has_experience" &&
    item.actions.some((value) => value.startsWith(EXPERIENCE_FOLLOWUP_PREFIX))) ?? false;
}
