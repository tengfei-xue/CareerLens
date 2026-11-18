export const answerLabels = { has_experience: "有相关经历", no_experience: "暂无相关经历", unsure: "暂不确定", skipped: "暂时跳过" } as const;
export type TaskAnswer = { question_id: string; status: keyof typeof answerLabels; detail: string };
export type TaskQuestion = { id: string; requirement_line: number; requirement: string; prompt: string; reason: "background_not_mentioned"; can_skip: true };
export type TaskInteraction = { task_id: string; run_id: string; task_version: number; available: boolean; continuation?: "review_plan";
  interaction: null | { revision: number; questions_digest: string; questions: TaskQuestion[]; answers: TaskAnswer[]; submitted_at: string | null } };
export type AnswerCommand = { run_id: string; expected_version: number; expected_revision: number; questions_digest: string; answers: TaskAnswer[] };
export type SubmitAnswers = AnswerCommand & { request_id: string };
const uuid = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v);
const positive = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) > 0;
function object(v: unknown): Record<string, unknown> {
  if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error("Invalid question response");
  return v as Record<string, unknown>;
}
export function parseTaskInteraction(raw: unknown, taskId: string): TaskInteraction {
  const data = object(raw);
  if (!uuid(data.task_id) || data.task_id !== taskId || !uuid(data.run_id) || !positive(data.task_version) ||
      typeof data.available !== "boolean" || data.available !== (data.interaction !== null)) throw new Error("Invalid question binding");
  if (data.continuation !== undefined && data.continuation !== "review_plan") throw new Error("Invalid continuation");
  const continuation = data.continuation === "review_plan" ? { continuation: "review_plan" as const } : {};
  if (!data.available) return { task_id: data.task_id, run_id: data.run_id, task_version: data.task_version, ...continuation, available: false, interaction: null };
  const i = object(data.interaction);
  if (!positive(i.revision) || i.revision > 100001 || typeof i.questions_digest !== "string" || !/^[0-9a-f]{64}$/.test(i.questions_digest) ||
      !Array.isArray(i.questions) || !i.questions.length || i.questions.length > 8 || !Array.isArray(i.answers) ||
      !(i.submitted_at === null || (typeof i.submitted_at === "string" && Number.isFinite(Date.parse(i.submitted_at))))) throw new Error("Invalid question set");
  const questions = i.questions.map((raw): TaskQuestion => {
    const q = object(raw);
    if (typeof q.id !== "string" || !/^[0-9a-f]{24}$/.test(q.id) || !positive(q.requirement_line) ||
        typeof q.requirement !== "string" || !q.requirement.trim() || q.requirement.length > 12000 ||
        typeof q.prompt !== "string" || !q.prompt.trim() || q.prompt.length > 12500 ||
        q.reason !== "background_not_mentioned" || q.can_skip !== true) throw new Error("Invalid question");
    return { id: q.id, requirement_line: q.requirement_line, requirement: q.requirement, prompt: q.prompt, reason: q.reason, can_skip: true };
  });
  const ids = new Set(questions.map(q => q.id));
  if (ids.size !== questions.length) throw new Error("Duplicate questions");
  const answers = i.answers.map((raw): TaskAnswer => {
    const a = object(raw);
    if (typeof a.question_id !== "string" || !ids.has(a.question_id) || typeof a.status !== "string" ||
        !Object.hasOwn(answerLabels, a.status) || typeof a.detail !== "string" || a.detail.length > 4000 ||
        (a.status === "has_experience" && !a.detail.trim()) || (a.status === "skipped" && a.detail !== "")) throw new Error("Invalid answer");
    return { question_id: a.question_id, status: a.status as TaskAnswer["status"], detail: a.detail };
  });
  if (new Set(answers.map(a => a.question_id)).size !== answers.length || (i.submitted_at && answers.length !== questions.length)) throw new Error("Invalid answer coverage");
  return { task_id: data.task_id, run_id: data.run_id, task_version: data.task_version, ...continuation, available: true,
    interaction: { revision: i.revision, questions_digest: i.questions_digest, questions, answers, submitted_at: i.submitted_at as string | null } };
}
export function answerCommand(view: TaskInteraction, answers: TaskAnswer[]): AnswerCommand {
  if (!view.interaction || view.interaction.submitted_at) throw new Error("Questions unavailable");
  return { run_id: view.run_id, expected_version: view.task_version, expected_revision: view.interaction.revision,
    questions_digest: view.interaction.questions_digest, answers: answers.map(a => ({ ...a, detail: a.detail.trim() })) };
}
export function validateAnswerReceipt(raw: unknown, taskId: string, command: SubmitAnswers) {
  const r = object(raw);
  if (r.task_id !== taskId || r.run_id !== command.run_id || r.request_id !== command.request_id ||
      r.expected_version !== command.expected_version || r.task_version !== command.expected_version + 1 ||
      r.revision !== command.expected_revision + 1) throw new Error("Invalid continuation receipt");
  if (r.continuation === "review_plan") {
    if (!positive(r.plan_revision) || r.plan_revision > 20 || typeof r.plan_digest !== "string" ||
        !/^[0-9a-f]{64}$/.test(r.plan_digest) || r.event_id !== undefined || r.delivery_no !== undefined) throw new Error("Invalid plan receipt");
  } else if (r.continuation !== undefined || !uuid(r.event_id) || !positive(r.delivery_no) ||
      r.plan_revision !== undefined || r.plan_digest !== undefined) throw new Error("Invalid continuation receipt");
  return r;
}
