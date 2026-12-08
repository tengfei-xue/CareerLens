import { validPreparationMemoryReferences, type CreatePreparationPlanInput, type PreparationDeliverable, type PreparationPlanReceipt } from "./roles-api.ts";
import type { MemoryReference } from "./memory-api";
import type { ModelPlan, ProfilePlan } from "./research-api";
import type { StorageLike } from "./workspace-store";

export const PREPARATION_SETUP_KEY = "cr.preparation-setup.v1";
export const PREPARATION_OUTPUTS: Array<{ id: PreparationDeliverable; title: string; detail: string }> = [
  { id: "gap_report", title: "岗位匹配报告", detail: "逐项整理岗位要求与现有经历" },
  { id: "skill_recommendations", title: "技能提升建议", detail: "围绕需要补充的内容整理学习重点" },
  { id: "interview_checklist", title: "准备清单", detail: "汇总需要练习和补充的内容" },
];
export type SetupDraft = {
  roleId: string; selected: PreparationDeliverable[]; duration: 600 | 1200 | 1800;
  identity: { requestId: string; payloadKey: string } | null; draftId: string | null;
  memoryReferences?: MemoryReference[];
};
function session(): StorageLike | null {
  try { return window.sessionStorage; } catch { return null; }
}
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
export function readSetupDraft(roleId: string, storage = session()): SetupDraft | null {
  try {
    const value = JSON.parse(storage?.getItem(PREPARATION_SETUP_KEY) ?? "null");
    if (!value || value.roleId !== roleId || !UUID.test(value.roleId) ||
        !Array.isArray(value.selected) || value.selected.length > 3 ||
        new Set(value.selected).size !== value.selected.length ||
        !value.selected.every((id: unknown) => PREPARATION_OUTPUTS.some((item) => item.id === id)) ||
        ![600, 1200, 1800].includes(value.duration) ||
        (value.memoryReferences !== undefined && (!validPreparationMemoryReferences(value.memoryReferences) ||
          value.memoryReferences.some((ref: MemoryReference) => Object.keys(ref).length !== 2))) ||
        !(value.draftId === null || typeof value.draftId === "string" && UUID.test(value.draftId)) ||
        !(value.identity === null || typeof value.identity === "object" &&
          typeof value.identity.requestId === "string" && UUID.test(value.identity.requestId) &&
          typeof value.identity.payloadKey === "string" && value.identity.payloadKey.length <= 2048)) return null;
    return value as SetupDraft;
  } catch { return null; }
}
export function saveSetupDraft(value: SetupDraft, storage = session()): void {
  try { storage?.setItem(PREPARATION_SETUP_KEY, JSON.stringify(value)); } catch { /* Browser-only recovery aid. */ }
}
export function clearSetupDraft(storage = session()): void {
  try { storage?.removeItem(PREPARATION_SETUP_KEY); } catch { /* Does not affect the saved server draft. */ }
}
export function updatePendingSetupDuration(roleId: string, duration: 600 | 1200 | 1800, storage = session()): void {
  const draft = readSetupDraft(roleId, storage);
  if (!draft || draft.draftId || draft.identity) return;
  saveSetupDraft({ ...draft, duration }, storage);
}
export function resolvePreparationRequest(previous: SetupDraft["identity"], input: Omit<CreatePreparationPlanInput, "request_id">,
  createId: () => string = () => crypto.randomUUID()): NonNullable<SetupDraft["identity"]> {
  const payloadKey = JSON.stringify(input);
  return previous?.payloadKey === payloadKey ? previous : { requestId: createId(), payloadKey };
}
export type PreparationExecutionPlan = ProfilePlan | ModelPlan;
export function assertPreparationDraft(plan: PreparationExecutionPlan, draft: PreparationPlanReceipt): void {
  const b = plan.snapshot.preparation;
  const s = draft.snapshot;
  // The planning contract normalizes line endings; saved role versions keep them.
  const normalized = (value: string) => value.replace(/\r\n?/g, "\n").trim();
  const memory = s.memory_selection ?? [];
  const facts = plan.snapshot.request.profile;
  const sameMemory = memory.every((fact, index) => {
    const actual = facts[facts.length - memory.length + index];
    return actual?.statement === fact.statement && actual.excerpt === fact.excerpt &&
      actual.evidence_status === fact.evidence_status;
  });
  if (!b || b.draft_id !== draft.id || b.draft_digest !== draft.digest ||
      b.role_id !== s.role.id || b.role_revision !== s.role.revision ||
      b.profile_version_id !== s.profile.version_id || b.profile_revision !== s.profile.revision ||
      b.time_budget_seconds !== s.time_budget_seconds ||
      JSON.stringify(b.deliverables) !== JSON.stringify(s.deliverables) ||
      !sameMemory ||
      plan.snapshot.request.job.title !== normalized(s.role.title) ||
      plan.snapshot.request.job.text !== normalized(s.role.description)) {
    throw new Error("方案与准备设置的版本不一致，请重新读取。");
  }
}

export type ConfirmationAttempt = { revision: number; digest: string };
export function confirmationStillUnknown(attempt: ConfirmationAttempt | null, current: PreparationExecutionPlan): boolean {
  return Boolean(attempt && current.snapshot.plan.status === "pending_confirmation" &&
    current.snapshot.plan.revision === attempt.revision && current.digest === attempt.digest);
}
