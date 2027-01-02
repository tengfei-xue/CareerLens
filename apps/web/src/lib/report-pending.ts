import type { ResearchStatus } from "./research-api.ts";

export type PendingReportMessage = {
  title: string;
  detail: string;
  actionHref: string;
  actionLabel: string;
};

export function pendingReportMessage(status: ResearchStatus | null): PendingReportMessage {
  if (!status) return { title: "报告还没有生成", detail: "报告在准备完成或部分完成后生成，可到进度页查看当前状态。", actionHref: "", actionLabel: "查看进度" };
  if (status.status === "waiting_user") {
    return { title: "这项准备还在等你处理", detail: "补充经历或确认方案后才会继续准备，报告会在完成时生成。", actionHref: "/plan", actionLabel: "去处理方案" };
  }
  if (status.status === "retry_wait") {
    return { title: "报告等待恢复发布", detail: "分析结果已保存。请核对恢复条件，确认后系统会重新检查引用并发布报告，不会重复调用模型。", actionHref: "/recovery", actionLabel: "查看恢复详情" };
  }
  if (status.status === "reconciling") {
    return { title: "正在核对模型结果", detail: "请求可能已经到达模型服务，系统正在核对账本和结果，不会重复调用。", actionHref: "/recovery", actionLabel: "查看核对详情" };
  }
  if (status.status === "failed") {
    return { title: "这次准备失败了", detail: "已确认的方案和回答会保留，可查看失败原因后决定是否重新执行。", actionHref: "/recovery", actionLabel: "查看失败原因" };
  }
  if (status.status === "cancelled") {
    return { title: "这次准备已取消", detail: "已确认的方案和回答会保留，可以查看取消记录或按相同岗位重新准备。", actionHref: "/recovery", actionLabel: "查看任务记录" };
  }
  if (status.status === "paused") {
    return { title: "任务已暂停", detail: "恢复执行后，报告会在完成时生成。", actionHref: "/recovery", actionLabel: "去恢复任务" };
  }
  return { title: "报告还没有生成", detail: "准备还在进行中，完成后报告会出现在这里。", actionHref: "", actionLabel: "查看进度" };
}
