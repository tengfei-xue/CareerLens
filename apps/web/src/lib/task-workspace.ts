import type { ModelPlan, ProfilePlan } from "./research-api";
import type { TaskInteraction } from "./task-interaction";

export function hasPendingTaskQuestions(taskId: string, status: { status: string; current_run_id: string | null; version: number } | null, view: TaskInteraction | null) {
  return Boolean(status?.status === "waiting_user" && view?.task_id === taskId &&
    view.run_id === status.current_run_id && view.task_version === status.version &&
    view.available && view.interaction && !view.interaction.submitted_at);
}

export function taskPlanState(taskId: string, profile: ProfilePlan | ModelPlan | null, model: ModelPlan | null) {
  if (profile?.task_id === taskId) return profile.snapshot.plan.status;
  if (model?.task_id === taskId) return model.snapshot.plan.status;
  return "unknown";
}

export function taskResultNavigation(available: boolean) {
  return available ? { disabled: false, reason: undefined } :
    { disabled: true, reason: "成果与引用在任务完成或部分完成后可用" };
}
