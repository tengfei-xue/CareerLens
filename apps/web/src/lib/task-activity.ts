export const ACTIVITY_LABELS = {
  queued: "任务已进入队列",
  running: "开始执行",
  resumed: "已安排继续执行",
  retry_scheduled: "已安排重新执行",
  paused: "任务已暂停",
  failed: "本次执行失败",
  cancelled: "任务已取消",
  succeeded: "本次执行完成",
  partial: "已生成部分成果",
  cancel_requested: "已收到取消请求",
  pause_requested: "已收到暂停请求",
  plan_pending_confirmation: "方案等待确认",
  plan_confirmed: "方案已确认",
  plan_rejected: "方案已取消",
  questions_pending: "等待你补充相关经历",
  answers_submitted: "已收到回答，已安排继续执行",
  model_publish_blocked: "成果发布受阻",
  model_publish_resumed: "已安排继续处理成果",
} as const;

export type TaskActivityEvent = {
  seq: number;
  run_id: string | null;
  event_type: keyof typeof ACTIVITY_LABELS;
  created_at: string;
};
export type TaskActivityPage = {
  task_id: string;
  current_run_id: string | null;
  items: TaskActivityEvent[];
  next_before: number | null;
};

export type ActivityFilter = "all" | "plan" | "execution" | "input" | "outcome";

const ACTIVITY_FILTER_EVENTS: Record<Exclude<ActivityFilter, "all">, ReadonlySet<TaskActivityEvent["event_type"]>> = {
  plan: new Set(["plan_pending_confirmation", "plan_confirmed", "plan_rejected"]),
  execution: new Set(["queued", "running", "resumed", "retry_scheduled", "paused", "cancel_requested", "pause_requested"]),
  input: new Set(["questions_pending", "answers_submitted"]),
  outcome: new Set(["failed", "cancelled", "succeeded", "partial", "model_publish_blocked", "model_publish_resumed"]),
};

export function matchesActivityFilter(event: TaskActivityEvent, filter: ActivityFilter): boolean {
  return filter === "all" || ACTIVITY_FILTER_EVENTS[filter].has(event.event_type);
}

/* 折叠控件展开后文案必须跟着变：否则用户点完看到的还是点之前那行字，
   无从判断自己到底点开了没有。 */
export function activityToggleLabel(open: boolean): string {
  return open ? "收起执行记录" : "查看执行记录";
}

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid task activity");
  return value as Record<string, unknown>;
}
const uuid = (value: unknown): value is string => typeof value === "string" &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
const sequence = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) > 0;

export function parseTaskActivity(raw: unknown, taskId: string, before?: number): TaskActivityPage {
  const data = object(raw);
  if (Object.keys(data).some((key) => !["task_id", "current_run_id", "items", "next_before"].includes(key)) ||
      !uuid(data.task_id) || data.task_id !== taskId ||
      !(data.current_run_id === null || uuid(data.current_run_id)) ||
      !Array.isArray(data.items) || data.items.length > 30 ||
      !(data.next_before === null || sequence(data.next_before))) throw new Error("Invalid task activity");
  let previous = before ?? Infinity;
  const items = data.items.map((raw): TaskActivityEvent => {
    const item = object(raw);
    if (Object.keys(item).some((key) => !["seq", "run_id", "event_type", "created_at"].includes(key)) ||
        !sequence(item.seq) || item.seq >= previous || !(item.run_id === null || uuid(item.run_id)) ||
        typeof item.event_type !== "string" || !Object.hasOwn(ACTIVITY_LABELS, item.event_type) ||
        typeof item.created_at !== "string" ||
        !/^[0-9]{4}-[0-9]{2}-[0-9]{2}T.+(?:Z|[+-][0-9]{2}:[0-9]{2})$/.test(item.created_at) ||
        !Number.isFinite(Date.parse(item.created_at))) throw new Error("Invalid task activity");
    previous = item.seq;
    return { seq: item.seq, run_id: item.run_id, event_type: item.event_type as TaskActivityEvent["event_type"], created_at: item.created_at };
  });
  if (data.next_before !== null && data.next_before !== items.at(-1)?.seq) throw new Error("Invalid task activity cursor");
  return { task_id: data.task_id, current_run_id: data.current_run_id, items, next_before: data.next_before };
}
