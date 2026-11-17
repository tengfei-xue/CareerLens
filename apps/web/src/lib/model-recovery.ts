export type ModelRecovery = {
  task_id: string; run_id: string | null; resume_no: number | null;
  eligible: boolean; reason: "ready" | "unsupported" | "control_requested" | "result_unknown" | "already_published" | "not_stopped" | "result_unavailable";
};
export type ModelRecoveryAttempt = { taskId: string; runId: string; requestId: string; resumeNo: number };
export type ModelRecoveryReceipt = { task_id: string; run_id: string; event_id: string; resume_no: number };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const reasons = new Set(["ready", "unsupported", "control_requested", "result_unknown", "already_published", "not_stopped", "result_unavailable"]);
function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid recovery response");
  return value as Record<string, unknown>;
}
function uuid(value: unknown): value is string { return typeof value === "string" && UUID.test(value); }
function generation(value: unknown): value is number { return Number.isInteger(value) && (value as number) >= 0 && (value as number) < 2147483647; }

export function parseModelRecovery(value: unknown, taskId: string): ModelRecovery {
  const data = object(value);
  if (data.task_id !== taskId || !uuid(data.task_id) ||
      !(data.run_id === null || uuid(data.run_id)) || !(data.resume_no === null || generation(data.resume_no)) ||
      typeof data.reason !== "string" || !reasons.has(data.reason) ||
      data.eligible !== (data.reason === "ready") ||
      (data.eligible && (!uuid(data.run_id) || !generation(data.resume_no)))) throw new Error("Invalid recovery response");
  return { task_id: taskId, run_id: data.run_id as string | null, resume_no: data.resume_no as number | null,
    eligible: data.eligible as boolean, reason: data.reason as ModelRecovery["reason"] };
}

export function parseRecoveryAttempt(value: unknown, taskId: string): ModelRecoveryAttempt {
  const data = object(value);
  if (data.taskId !== taskId || !uuid(data.taskId) || !uuid(data.runId) || !uuid(data.requestId) || !generation(data.resumeNo))
    throw new Error("Invalid recovery request");
  return { taskId, runId: data.runId, requestId: data.requestId, resumeNo: data.resumeNo };
}

export function parseRecoveryReceipt(value: unknown, attempt: ModelRecoveryAttempt): ModelRecoveryReceipt {
  const data = object(value);
  if (data.task_id !== attempt.taskId || data.run_id !== attempt.runId || !uuid(data.event_id) ||
      data.resume_no !== attempt.resumeNo + 1) throw new Error("Invalid recovery receipt");
  return { task_id: attempt.taskId, run_id: attempt.runId, event_id: data.event_id, resume_no: data.resume_no as number };
}

export function recoveryStorageKey(taskId: string): string { return `cr-model-recovery-v1:${taskId}`; }
