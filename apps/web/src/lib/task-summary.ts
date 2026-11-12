export type StatusSummary = { headline: string; detail: string; hasReport: boolean; active: boolean };

const summaries = new Map<string, Omit<StatusSummary, "hasReport" | "active">>([
  ["waiting_user", { headline: "计划等待你确认", detail: "确认研究计划后才会开始执行。" }],
  ["queued", { headline: "已排队，等待开始", detail: "执行进程空闲后开始研究。本页会自动刷新状态。" }],
  ["running", { headline: "正在研究", detail: "正在读取来源并整理证据，完成后可以在这里打开报告。" }],
  ["retry_wait", { headline: "等待重试", detail: "上一次执行没有完成，系统会按计划重试。" }],
  ["reconciling", { headline: "结果待核对", detail: "模型结果无法确定，系统不会自动重新生成。" }],
  ["paused", { headline: "已暂停", detail: "研究尚未完成。" }],
  ["succeeded", { headline: "研究已完成", detail: "报告和引用已生成。" }],
  ["partial", { headline: "部分完成", detail: "报告已生成，但只覆盖了可用的来源。阅读时请先看未覆盖的内容。" }],
  ["failed", { headline: "研究未完成", detail: "这次研究没有生成报告。" }],
  ["cancelled", { headline: "已取消", detail: "研究已取消，没有生成报告。" }],
]);

const activeStates = new Set(["queued", "running", "retry_wait"]);

export function summarizeStatus(status: string): StatusSummary {
  const known = summaries.get(status) ?? { headline: "状态无法识别", detail: "请稍后刷新，或保留任务 ID 联系维护者。" };
  return { ...known, hasReport: status === "succeeded" || status === "partial", active: activeStates.has(status) };
}
