import type { PreparationPlanReceipt } from "./roles-api.ts";

type FocusItem = PreparationPlanReceipt["snapshot"]["preparation_focus"][number];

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
 * One line under a requirement: what the saved background already covers, plus
 * whether this plan carries a supplement. The two are reported separately so a
 * reader never sees "no experience record" next to an attached supplement.
 */
export function backgroundNote(
  item: FocusItem,
  supplemented: ReadonlySet<number>,
): string {
  if (item.status === "related_background") {
    const titles = [...new Set(item.related_background
      .map((entry) => entry.title.trim())
      .filter((title) => title && title !== "职业概况"))];
    return titles.length ? `已有经历：${titles.join("、")}` : "已有相关经历";
  }
  return supplemented.has(item.line)
    ? "个人背景里没有相关经历，本次已补充"
    : "个人背景里还没有相关经历记录";
}
