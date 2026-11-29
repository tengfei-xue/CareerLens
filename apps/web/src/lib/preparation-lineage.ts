import { normalizeTaskId } from "./task-session.ts";

type FollowupPlan = {
  snapshot: {
    followup_task_id?: string;
  };
};

export function previousPreparationTaskId(plan: FollowupPlan | null, currentTaskId: string): string | null {
  const previous = normalizeTaskId(plan?.snapshot.followup_task_id ?? "");
  if (!previous) return null;
  return previous === normalizeTaskId(currentTaskId) ? null : previous;
}
