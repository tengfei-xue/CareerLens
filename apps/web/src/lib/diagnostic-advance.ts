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

/* ── 结果页的收敛规则 ──────────────────────────────────────────────────
   后端按「判定类别」生成文案，同类要求的 explanation、unknowns 完全相同，
   行动正文也只换一下要求文本。逐条原样铺开时，同一句话会在一页里出现十次，
   用户读到的不是结论而是一堆重复。下面把「同类只说一次」做成纯函数：
   分组、去重、汇总都在这里，页面只负责按结果渲染。 */

export type AssessmentLike = {
  requirement_id: string;
  relation: string;
  explanation: string;
  unknowns: readonly string[];
};

/* 用户最先要处理的事排在最前：有矛盾、有待确认的先看，已经有实践支持的垫底。 */
const RELATION_ORDER = [
  "conflicting_facts",
  "unclear_user_claim",
  "learning_or_exposure_only",
  "no_relevant_fact",
  "direct_practice_claim",
  "related_practice_claim",
];

export function groupAssessments<T extends AssessmentLike>(assessments: readonly T[]): Array<{ relation: string; items: T[] }> {
  const buckets = new Map<string, T[]>();
  for (const item of assessments) {
    const list = buckets.get(item.relation);
    if (list) list.push(item);
    else buckets.set(item.relation, [item]);
  }
  const known = RELATION_ORDER.filter((key) => buckets.has(key)).map((key) => ({ relation: key, items: buckets.get(key)! }));
  const extra = [...buckets.entries()].filter(([key]) => !RELATION_ORDER.includes(key)).map(([relation, items]) => ({ relation, items }));
  return [...known, ...extra];
}

/** 页面上只说一次的「还需要你确认」：后端给每条非直接实践的要求都挂了同一句。 */
export function uniqueUnknowns(assessments: readonly AssessmentLike[]): string[] {
  const seen = new Set<string>();
  const unique: string[] = [];
  for (const assessment of assessments) {
    for (const item of assessment.unknowns) {
      if (seen.has(item)) continue;
      seen.add(item);
      unique.push(item);
    }
  }
  return unique;
}

const RELATION_PHRASE: Record<string, string> = {
  conflicting_facts: "项的经历描述互相矛盾，需要你澄清",
  unclear_user_claim: "项有相关经历，但看不出做到了什么程度",
  learning_or_exposure_only: "项只有学习或接触记录",
  no_relevant_fact: "项在你的经历里没有找到可确认的材料",
  direct_practice_claim: "项有直接相关的实践描述（自述，未经核实）",
  related_practice_claim: "项有相关的实践描述",
};

/** 一句话说完这次分析得出了什么。
 *  后端 headline 只说「已完成对照」，用户看完不知道结果是什么；这里按判定类别汇总。 */
export function diagnosticConclusion(counts: { assessed: number; unassessed: number; byRelation: Record<string, number> }): string {
  const { assessed, unassessed, byRelation } = counts;
  if (assessed <= 0) return unassessed > 0 ? `有 ${unassessed} 项要求没有完成评估，这次给不出结论。` : "";
  const parts = RELATION_ORDER.filter((key) => (byRelation[key] ?? 0) > 0).map((key) => `${byRelation[key]} ${RELATION_PHRASE[key]}`);
  for (const [key, count] of Object.entries(byRelation)) {
    if (!RELATION_ORDER.includes(key) && count > 0) parts.push(`${count} 项需要你确认`);
  }
  const tail = unassessed > 0 ? `另有 ${unassessed} 项要求没有完成评估。` : "";
  return parts.length ? `${assessed} 项要求里，${parts.join("；")}。${tail}` : `${assessed} 项要求都已完成评估。${tail}`;
}

export type ActionLike = {
  action_id: string;
  action_type: string;
  target_requirement_ids: readonly string[];
  action: string;
  completion_evidence: string;
};

/** 行动正文开头又写了一遍要求原文，而标题已经是这条要求；
 *  「请向招聘方确认 req-1「…」」这类夹在句中的引用同样只指向同一条要求。 */
export function actionInstruction(action: string): string {
  return action
    .replace(/^\s*(?:req-\d+)?\s*「[^」]*」\s*[：:]\s*/, "")
    .replace(/req-\d+\s*「[^」]*」/g, "这条要求")
    .trim();
}

export function groupActions<T extends ActionLike>(actions: readonly T[]): Array<{ type: string; completions: string[]; steps: Array<{ instruction: string; items: T[] }> }> {
  const buckets = new Map<string, T[]>();
  for (const item of actions) {
    const list = buckets.get(item.action_type);
    if (list) list.push(item);
    else buckets.set(item.action_type, [item]);
  }
  return [...buckets.entries()].map(([type, items]) => {
    /* 同一类行动里，说明文字相同的归成一步：说明只写一次，
       后面紧跟这一步涉及的要求，读的人不用自己在两段说明之间对号入座。 */
    const steps = new Map<string, T[]>();
    for (const item of items) {
      const instruction = actionInstruction(item.action);
      const list = steps.get(instruction);
      if (list) list.push(item);
      else steps.set(instruction, [item]);
    }
    return {
      type,
      completions: [...new Set(items.map((item) => item.completion_evidence))],
      steps: [...steps.entries()].map(([instruction, stepItems]) => ({ instruction, items: stepItems })),
    };
  });
}

/** 后端一次最多给 5 条行动；没被行动覆盖的要求要说清楚，否则用户以为它们没问题。 */
export function requirementsWithoutAction(acceptedIds: readonly string[], actions: readonly ActionLike[]): string[] {
  const covered = new Set(actions.flatMap((action) => action.target_requirement_ids));
  return acceptedIds.filter((id) => !covered.has(id));
}

/** 页头数字要说的是「会参与分析的要求」：被排除的条目不进分析，
 *  把它算进「待确认」会让用户排除完一条后数字一动不动。 */
export function reviewCounts(requirements: readonly { decision: string }[]): { accepted: number; excluded: number } {
  let excluded = 0;
  for (const item of requirements) if (item.decision === "excluded") excluded += 1;
  return { accepted: requirements.length - excluded, excluded };
}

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
