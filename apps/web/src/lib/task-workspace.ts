import type { ModelPlan, ProfilePlan } from "./research-api";

export function taskPlanState(taskId: string, profile: ProfilePlan | null, model: ModelPlan | null) {
  if (profile?.task_id === taskId) return profile.snapshot.plan.status;
  if (model?.task_id === taskId) return model.snapshot.plan.status;
  return "unknown";
}

export function taskResultNavigation(available: boolean) {
  return available ? { disabled: false, reason: undefined } :
    { disabled: true, reason: "成果与引用在任务完成或部分完成后可用" };
}
