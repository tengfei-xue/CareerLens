import type { Requirement } from "./diagnostic-api.ts";

const CATEGORY_LABELS: Record<string, string> = {
  skill: "技能",
  responsibility: "工作职责",
  experience: "经验",
  domain_knowledge: "领域知识",
  constraint: "岗位条件",
  other: "其他",
};
const PRIORITY_LABELS: Record<string, string> = {
  required: "必需",
  preferred: "优先考虑",
  responsibility: "职责要求",
  constraint: "岗位条件",
  unspecified: "未说明",
};

/* 「工作职责 · 职责要求」「岗位条件 · 岗位条件」：类别和优先级各写一遍同一件事，
   读的人只会觉得重复。「未说明」则什么都没说——那只是系统没判断出来。
   只显示优先级就够了；类别和优先级撞词时不重复，系统没判断出来时不显示。 */
/* 两个字段用不同写法表达同一个概念（工作职责 / 职责要求），字面比较抓不到。 */
const SAME_CONCEPT: Record<string, string> = { responsibility: "职责", constraint: "岗位条件" };

export function requirementMetaLabel(category: string, priority: string): string {
  const priorityLabel = PRIORITY_LABELS[priority];
  if (!priorityLabel || priority === "unspecified") return "";
  const categoryLabel = CATEGORY_LABELS[category];
  if (!categoryLabel || categoryLabel === priorityLabel) return priorityLabel;
  if (SAME_CONCEPT[category] && SAME_CONCEPT[category] === SAME_CONCEPT[priority]) return priorityLabel;
  return `${categoryLabel} · ${priorityLabel}`;
}

/* outcome 的 complete 指的是「每条要求都评估过了」，不是「你的经历覆盖了全部要求」。
   原来标成「覆盖完整」，下面却是一排「暂无证据」，用户只会以为自己全满足。 */
export function diagnosticOutcomeLabel(outcome: string, unassessed: number): string {
  if (outcome === "complete") return "已逐条评估完成";
  if (outcome === "partial") return unassessed > 0 ? `有 ${unassessed} 项要求未评估` : "部分要求未评估";
  return "无法安全完成分析";
}

/* 审阅 → 确认 → 执行 三次点击之间，页面展示的内容完全一样：
   用户看的是同一份岗位要求，却被迫点三次才拿到结果。
   这里只描述「当前状态还需要走哪些状态迁移」，页面据此一次做完，
   不改变后端的状态机，也不跳过任何一次迁移。 */

export type DiagnosticState = "draft" | "reviewed" | "confirmed" | "executed";
export type DiagnosticTransition = "reviewed" | "confirmed" | "execute";

export function remainingTransitions(state: DiagnosticState): DiagnosticTransition[] {
  if (state === "draft") return ["reviewed", "confirmed", "execute"];
  if (state === "reviewed") return ["confirmed", "execute"];
  if (state === "confirmed") return ["execute"];
  return [];
}

/** 已保存的岗位用它的 id：同一个岗位再次分析会更新同一条记录，而不是堆一堆重复记录。 */
export function diagnosticJobId(roleId: string | null): string {
  return roleId ?? crypto.randomUUID();
}

/** 分析结果页去准备时带上发起分析的岗位，用户不必再选一次。 */
export function preparationHref(roleId: string | null): string {
  return roleId ? "/research/new?roleId=" + encodeURIComponent(roleId) : "/research/new";
}

type AssessmentRef = { requirement_id: string; personal_evidence_ids: readonly string[] };

/** 行动里的「参考经历」跳到引用这段经历的那条要求上，而不是跳到那行经历文字上：
 *  同一段经历会被多条要求同时引用，页面上出现的是好几段一模一样的文字，
 *  只跳到文字行会把所属的要求标题滚出视口，用户看不出自己跳到了哪条要求下面。
 *  落点放在要求标题上，要求和它引用的经历就同时在眼前。
 *  行动针对的要求没引用这段经历时，退回第一次引用它的要求；都没有引用时返回 null，
 *  调用方据此只显示文字，不给一个点了不动的链接。 */
export function evidenceAnchorHref(
  targetRequirementIds: readonly string[],
  evidenceId: string,
  assessments: readonly AssessmentRef[],
): string | null {
  const cites = (requirementId: string) =>
    assessments.some((item) => item.requirement_id === requirementId && item.personal_evidence_ids.includes(evidenceId));
  const requirementId = targetRequirementIds.find(cites)
    ?? assessments.find((item) => item.personal_evidence_ids.includes(evidenceId))?.requirement_id;
  return requirementId ? `#${requirementId}` : null;
}

export type RequirementEdits = Record<string, Partial<Requirement>>;

/** 把用户在页面上的审阅修改整理成后端接受的变更体。 */
export function reviewChanges(edits: RequirementEdits): Record<string, object> {
  const changes: Record<string, object> = {};
  for (const [key, patch] of Object.entries(edits)) {
    const clean: Record<string, unknown> = {};
    if (patch.normalized_text !== undefined) clean.normalized_text = patch.normalized_text;
    if (patch.category !== undefined) clean.category = patch.category;
    if (patch.priority !== undefined) clean.priority = patch.priority;
    if (patch.decision !== undefined) {
      clean.decision = patch.decision;
      clean.exclusion_reason = patch.decision === "excluded"
        ? patch.exclusion_reason || "用户审阅后排除该项"
        : null;
    }
    changes[key] = clean;
  }
  return changes;
}
