import type { ModelPlan, ProfilePlan, ResearchStatus } from "./research-api.ts";
import type { PreparationPlanReceipt } from "./roles-api.ts";
import type { RolePreparationContext } from "./roles-api.ts";
import type { TaskActivityEvent } from "./task-activity.ts";
import { failureAdvice, failureLabel } from "./task-notice.ts";

export type TaskView = "plan" | "questions" | "running" | "paused" | "recovery" | "failed" | "completed";

export function taskView(status: ResearchStatus | null, plan: ProfilePlan | ModelPlan | null): TaskView {
  if (status?.status === "succeeded" || status?.status === "partial") return "completed";
  if (status?.status === "paused") return "paused";
  if (status?.status === "retry_wait") return "recovery";
  if (["failed", "cancelled", "reconciling"].includes(status?.status ?? "")) return "failed";
  if (
    status?.status === "waiting_user"
    && plan?.task_id === status.id
    && plan.run_id === status.current_run_id
  ) {
    if (plan.snapshot.plan.status === "pending_confirmation") return "plan";
    if (plan.snapshot.plan.status === "confirmed") return "questions";
  }
  return "running";
}

export function taskControls(status: ResearchStatus, hasConfirmedPlan: boolean) {
  const active = status.status === "queued" || status.status === "running";
  const allows = (action: string) => status.available_actions?.includes(action) ?? true;
  return {
    canPause: active && !status.cancel_requested && !status.pause_requested && allows("pause"),
    canCancel: (active || status.status === "paused") && !status.cancel_requested && allows("cancel"),
    canResume: status.status === "paused" && !status.cancel_requested && (status.available_actions?.includes("resume") ?? hasConfirmedPlan),
    canRetry: status.status === "failed" && Boolean(status.current_run_id) &&
      (status.available_actions?.includes("retry") ?? status.retry_available === true),
    canClose: status.status === "reconciling" && allows("close"),
    pending: active && (status.pause_requested || status.cancel_requested),
  };
}

export function sameControlTarget(previous: ResearchStatus, current: ResearchStatus) {
  return previous.id === current.id && previous.current_run_id === current.current_run_id && previous.version === current.version;
}

export function backgroundIsStale(
  draft: PreparationPlanReceipt | null,
  context: RolePreparationContext | null,
): boolean {
  if (!draft || !context) return false;
  const decisionsChanged = draft.snapshot.decisions_sha256 === undefined
    ? context.decisions?.some((item) => item.is_current) === true
    : draft.snapshot.decisions_sha256 !== context.decisions_sha256;
  return draft.snapshot.role.id !== context.role.id || draft.snapshot.role.revision !== context.role.revision ||
    draft.snapshot.role.sha256 !== context.role.content_sha256 ||
    draft.snapshot.profile.revision !== context.profile.revision ||
    draft.snapshot.profile.sha256 !== context.profile.content_sha256 ||
    decisionsChanged;
}

export type MilestoneState = "done" | "active" | "paused" | "failed" | "todo";
export type Milestone = { title: string; detail: string; state: MilestoneState };

export function milestones(view: TaskView): Milestone[] {
  if (view === "completed") return [
    { title: "核对岗位要求与个人背景", detail: "已完成", state: "done" },
    { title: "整理面试重点与高频追问", detail: "已完成", state: "done" },
    { title: "汇总生成准备报告", detail: "已保存至「我的报告」", state: "done" },
  ];
  if (view === "failed") return [
    { title: "核对岗位要求与个人背景", detail: "已确认的方案和内容仍会保留", state: "todo" },
    { title: "整理面试重点与高频追问", detail: "本次没有完成", state: "failed" },
    { title: "汇总生成准备报告", detail: "等待前面的步骤完成", state: "todo" },
  ];
  if (view === "paused" || view === "recovery") return [
      { title: "核对岗位要求与个人背景", detail: "方案与已保存内容仍会保留", state: "paused" },
    { title: "整理面试重点与高频追问", detail: "已暂停，等待继续", state: "paused" },
    { title: "汇总生成准备报告", detail: "尚未开始", state: "todo" },
  ];
  return [
    { title: "核对岗位要求与个人背景", detail: "按已确认的方案处理", state: "active" },
    { title: "整理面试重点与高频追问", detail: "正在查阅资料并整理内容", state: "active" },
    { title: "汇总生成准备报告", detail: "完成后可在这里查看", state: "todo" },
  ];
}

export function taskExplanation(status: ResearchStatus | null): { title: string; detail: string } {
  if (!status) return { title: "正在读取任务状态", detail: "正在核对已保存的方案与执行记录。" };
  if (status.status === "succeeded") return { title: "准备报告已生成", detail: "本次准备已完成，可以打开报告核对内容与引用。" };
  if (status.status === "partial") return { title: "准备报告已生成", detail: "报告只覆盖了本次可用资料，阅读时请先核对未覆盖的内容。" };
  if (status.status === "paused") return { title: "准备任务已暂停", detail: "已保存的内容会保留。继续后将接着处理尚未完成的步骤。" };
  if (status.status === "reconciling") return { title: "模型结果待核对", detail: "模型请求的结果暂时无法确认，费用预留已保留。可以结束这次准备，系统会保留记录。" };
  if (status.status === "cancelled") return { title: "准备任务已取消", detail: "本次没有生成报告，已保存的方案与记录仍然保留。" };
  if (status.status === "retry_wait") return {
    title: "报告等待恢复发布",
    detail: "分析结果已保存。请核对恢复条件，确认后将重新检查引用并发布报告，无需再次生成。",
  };
  if (status.status === "failed") {
    const code = status.error_code;
    const retry = status.available_actions?.includes("retry") ?? status.retry_available;
    const next = retry ? "确认重试将创建一次新的运行，并保留原记录。"
      : code ? failureAdvice(code)[1] : "已保存的方案和回答会保留。";
    return { title: "准备任务中断了", detail: (code ? failureLabel(code) : "本次执行未能完成") + "。" + next };
  }
  if (status.status === "waiting_user") return { title: "等待补充经历", detail: "提交回答后将继续整理报告。" };
  if (status.status === "queued") return { title: "准备任务已排队", detail: "方案已确认，等待开始查阅资料。本页会自动更新状态。" };
  return { title: "正在整理面试重点与追问要点", detail: "你可以留在这里等结果，也可以稍后从准备记录回来。" };
}

export function timeLabel(value: string | null | undefined): string | null {
  if (!value || !Number.isFinite(Date.parse(value))) return null;
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  }).format(new Date(value));
}

export function elapsedLabel(events: readonly TaskActivityEvent[], currentRunId: string | null): string | null {
  const start = events.find((event) => event.event_type === "running" && event.run_id === currentRunId);
  const end = events.find((event) => ["succeeded", "partial", "failed", "cancelled", "paused"].includes(event.event_type) && event.run_id === currentRunId);
  if (!start || !end) return null;
  const seconds = Math.max(0, Math.round((Date.parse(end.created_at) - Date.parse(start.created_at)) / 1000));
  return seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${String(seconds % 60).padStart(2, "0")} 秒`;
}
