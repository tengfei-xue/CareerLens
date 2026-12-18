import type { MemoryFact, MemorySuggestion } from "./memory-api.ts";
import type { RoleRecord } from "./roles-api.ts";

/* 分析一个岗位需要两样输入：岗位原文和可对照的个人经历。
   这两样系统都已经有，用户不该再抄一遍：
   - 岗位来自「目标岗位」里保存的记录（含完整岗位描述）；
   - 经历来自「我的经历」里已保存且仍有效的记录。
   下面的函数只负责把已有数据整理成分析请求需要的形状，不做任何网络请求，
   页面据此决定预填什么、还差什么。 */

/** 分析请求里岗位字段的上限，与后端一致。 */
export const DIAGNOSTIC_JOB_TEXT_LIMIT = 12000;
/** 分析请求最多接受的经历条数，与后端一致。 */
export const DIAGNOSTIC_FACT_LIMIT = 12;

export type DiagnosticDraft = {
  title: string;
  company: string | null;
  location: string | null;
  description: string;
  facts: string[];
  roleId: string | null;
};

export function usableMemoryFacts(facts: readonly MemoryFact[], now = Date.now()): MemoryFact[] {
  return facts.filter((fact) => fact.status === "active" &&
    fact.provenance_kind !== "profile_target" &&
    (!fact.expires_at || Date.parse(fact.expires_at) > now));
}

export function diagnosticDraftFromRole(role: RoleRecord): DiagnosticDraft {
  return {
    title: role.title,
    company: role.company,
    location: role.location,
    description: role.description.slice(0, DIAGNOSTIC_JOB_TEXT_LIMIT),
    facts: [],
    roleId: role.id,
  };
}

/** 把已保存的经历直接作为分析用的经历，不再要求用户重写一遍。 */
export function diagnosticFactsFromMemory(facts: readonly MemoryFact[]): string[] {
  return usableMemoryFacts(facts)
    .map((fact) => fact.statement.trim())
    .filter((statement) => statement.length > 0 && statement.length <= 500)
    .slice(0, DIAGNOSTIC_FACT_LIMIT);
}

/** 个人背景里的工作、项目和教育经历同样是系统已知信息，可以直接对照。
    求职方向描述的是想要什么，不是做过什么，不作为经历。 */
export function diagnosticFactsFromProfile(suggestions: readonly MemorySuggestion[]): string[] {
  const statements: string[] = [];
  for (const suggestion of suggestions) {
    if (suggestion.source === "profile_target" || suggestion.source === "task_answer") continue;
    const statement = suggestion.statement.trim();
    if (!statement || statement.length > 500) continue;
    statements.push(statement);
  }
  return statements.slice(0, DIAGNOSTIC_FACT_LIMIT);
}

/** 已保存的经历优先；不够时用个人背景里的经历补足，仍然不超过上限。 */
export function diagnosticFacts(sources: { saved: readonly MemoryFact[]; profile: readonly MemorySuggestion[] }): string[] {
  const merged = [...diagnosticFactsFromMemory(sources.saved), ...diagnosticFactsFromProfile(sources.profile)];
  const unique: string[] = [];
  for (const statement of merged) {
    if (!unique.includes(statement)) unique.push(statement);
    if (unique.length === DIAGNOSTIC_FACT_LIMIT) break;
  }
  return unique;
}
