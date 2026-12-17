import { coverageLabel, requirementCoverage } from "./role-coverage.ts";
import type { PreparationPlanReceipt, RequirementDecisionStatus } from "./roles-api.ts";
import type { TaskAnswer, TaskQuestion } from "./task-interaction.ts";

type FocusItem = PreparationPlanReceipt["snapshot"]["preparation_focus"][number];
export type AnswerRound = { questions: readonly TaskQuestion[]; answers: readonly TaskAnswer[] };
type Answered = ReadonlyMap<number, TaskAnswer["status"]>;
const NO_ANSWERS: Answered = new Map();

/**
 * Lines the user typed a supplement for in this plan. ``preparation_focus`` is
 * built when the draft is created, so it only knows whether the saved
 * background mentions a requirement; the supplement is a separate, plan-scoped
 * fact and must not be read as background coverage.
 */
export function supplementedLines(
  answers: PreparationPlanReceipt["snapshot"]["followup_answers"],
): ReadonlySet<number> {
  return new Set((answers ?? []).map((entry) => entry.line));
}

/**
 * What the user answered about each requirement while preparing this plan.
 *
 * These answers live on the plan (``answer_round`` / ``answer_batches``), not
 * on the draft snapshot, so a plan that only reads the draft reports "no
 * experience record" on lines the user has already answered. A later round
 * re-asks the same line with more detail, so the newest answer wins.
 */
export function answeredLines(rounds: readonly AnswerRound[] | undefined): Answered {
  const byLine = new Map<number, TaskAnswer["status"]>();
  for (const round of rounds ?? []) {
    for (const question of round.questions) {
      const answer = round.answers.find((entry) => entry.question_id === question.id);
      if (answer) byLine.set(question.requirement_line, answer.status);
    }
  }
  return byLine;
}

/* Skipping a question is not an answer about the requirement, so it never
   overrides what the saved background shows. An answer given for this plan is
   newer than the self-report saved with the draft, so it takes precedence. */
function selfReport(item: FocusItem, answered: Answered): RequirementDecisionStatus | null {
  const status = answered.get(item.line);
  return (status === undefined || status === "skipped" ? null : status) ?? item.self_report_status ?? null;
}

/** Whether this plan has some experience to work from for the requirement. */
export function focusCovered(item: FocusItem, supplemented: ReadonlySet<number>, answered: Answered = NO_ANSWERS): boolean {
  const status = selfReport(item, answered);
  if (status) return requirementCoverage({ status: item.status }, { status }) === "covered";
  return item.status === "related_background" || supplemented.has(item.line);
}

/**
 * One line under a requirement: what the saved background already covers, plus
 * what the user answered about it in this plan. A line the user has answered
 * reports that answer, in the same words the role page uses, so a reader never
 * sees "no record" next to an answer they just gave.
 */
export function backgroundNote(
  item: FocusItem,
  supplemented: ReadonlySet<number>,
  answered: Answered = NO_ANSWERS,
): string {
  const status = selfReport(item, answered);
  if (!status && item.status === "related_background") {
    const titles = [...new Set(item.related_background
      .map((entry) => entry.title.trim())
      .filter((title) => title && title !== "职业概况"))];
    return titles.length ? `已有经历：${titles.join("、")}` : "已有相关经历";
  }
  const note = coverageLabel(requirementCoverage({ status: item.status }, { status }), status);
  if (status) return note;
  if (supplemented.has(item.line)) return `${note}，本次已补充`;
  return answered.has(item.line) ? `${note}，你暂时跳过了这一条` : note;
}
