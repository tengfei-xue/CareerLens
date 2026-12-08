export type StatusSummary = { headline: string; detail: string; hasReport: boolean; active: boolean };

const summaries = new Map<string, Omit<StatusSummary, "hasReport" | "active">>([
  ["waiting_user", { headline: "任务等待你的处理", detail: "请查看当前方案和状态，确认需要处理的事项。" }],
  ["queued", { headline: "已排队，等待开始", detail: "执行进程空闲后开始处理准备。本页会自动刷新状态。" }],
  ["running", { headline: "正在执行准备", detail: "正在查阅资料并整理内容，完成后可以在这里查看面试报告。" }],
  ["retry_wait", { headline: "等待恢复处理", detail: "执行进度已保留，请前往中断处理核对恢复条件。" }],
  ["reconciling", { headline: "这次没有生成报告", detail: "分析结果没有返回。你可以按相同岗位重新准备，原任务记录会保留。" }],
  ["paused", { headline: "任务已暂停", detail: "准备尚未完成。" }],
  ["succeeded", { headline: "准备已完成", detail: "面试报告和引用出处已生成。" }],
  ["partial", { headline: "任务部分完成", detail: "已生成部分面试报告，但只覆盖了可用的资料。阅读时请先看未覆盖的内容。" }],
  ["failed", { headline: "准备未完成", detail: "这次任务没有生成面试报告。" }],
  ["cancelled", { headline: "任务已取消", detail: "准备已取消，没有生成面试报告。" }],
]);

const activeStates = new Set(["queued", "running", "retry_wait"]);

export function summarizeStatus(status: string): StatusSummary {
  const known = summaries.get(status) ?? { headline: "状态无法识别", detail: "请稍后刷新，或保留任务 ID 联系维护者。" };
  return { ...known, hasReport: status === "succeeded" || status === "partial", active: activeStates.has(status) };
}
