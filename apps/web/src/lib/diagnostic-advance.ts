import type { Requirement } from "./diagnostic-api.ts";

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
