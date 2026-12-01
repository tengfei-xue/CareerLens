import type { ReactNode } from "react";
import { Badge } from "./shadcn";
import Icon from "./icon";
import { cn } from "./lib/utils";

export type StatusTone = "green" | "amber" | "blue" | "red" | "gray";

const STATUS_VIEW: Record<string, { label: string; tone: StatusTone; note: string }> = {
  waiting_user: { label: "等待你确认", tone: "amber", note: "任务方案或补充信息等待你的决定，任务不会自行开始。" },
  queued: { label: "排队中", tone: "blue", note: "任务已排队，等待执行进程开始。" },
  running: { label: "执行中", tone: "blue", note: "执行进程正在查阅资料并整理内容。" },
  retry_wait: { label: "等待恢复", tone: "amber", note: "进度已保留，请查看中断处理并核对恢复条件。" },
  reconciling: { label: "结果待核对", tone: "amber", note: "模型结果无法确定，系统不会自动重新生成。" },
  paused: { label: "已暂停", tone: "gray", note: "准备任务已暂停，尚未完成。" },
  succeeded: { label: "已完成", tone: "green", note: "准备成果与引用出处已生成。" },
  partial: { label: "部分完成", tone: "amber", note: "已生成部分准备成果，但只覆盖可用资料；未覆盖内容需要单独确认。" },
  failed: { label: "失败", tone: "red", note: "本次准备任务没有生成成果。" },
  cancelled: { label: "已取消", tone: "gray", note: "准备任务已取消，没有生成成果。" },
  pending_confirmation: { label: "计划待确认", tone: "amber", note: "确认当前计划版本后才会开始执行。" },
  confirmed: { label: "计划已确认", tone: "green", note: "任务方案已确认，任务已进入执行。" },
  rejected: { label: "计划已拒绝", tone: "gray", note: "计划被拒绝，没有执行。" },
  active: { label: "有效", tone: "green", note: "当前版本有效。" },
  invalidated: { label: "已失效", tone: "gray", note: "不再允许用于新研究；已确认的研究保持原样。" },
  expired: { label: "已过期", tone: "amber", note: "已过有效期。" },
  planned: { label: "待开始", tone: "gray", note: "用户计划中的准备项，尚未完成。" },
  doing: { label: "进行中", tone: "blue", note: "用户标记为进行中的准备项。" },
  done: { label: "已完成", tone: "green", note: "由用户确认完成。" },
  ready: { label: "可用", tone: "green", note: "服务端已确认可用。" },
  unavailable: { label: "不可用", tone: "gray", note: "服务端未提供该能力。" },
  unknown: { label: "状态未知", tone: "gray", note: "服务端返回了无法识别的状态。" },
};

export function statusView(value: string | null | undefined) {
  if (!value) return STATUS_VIEW.unknown!;
  return STATUS_VIEW[value] ?? STATUS_VIEW.unknown!;
}

export default function StatusLabel({ value, label, tone }: { value?: string | null; label?: string; tone?: StatusTone }) {
  const view = statusView(value);
  return (
    <Badge
      variant={tone ?? view.tone}
      className="state before:h-1.5 before:w-1.5 before:rounded-full before:bg-current"
      title={label ? undefined : view.note}
    >
      {label ?? view.label}
    </Badge>
  );
}

export type EvidenceClass =
  | "experience"
  | "project"
  | "self_reported"
  | "learning"
  | "insufficient"
  | "conflict"
  | "gap"
  | "fact"
  | "inference";

const EVIDENCE_LABEL: Record<EvidenceClass, string> = {
  experience: "工作经历",
  project: "项目",
  self_reported: "个人自述",
  learning: "学习笔记",
  insufficient: "证据不足",
  conflict: "存在冲突",
  gap: "已确认差距",
  fact: "资料事实",
  inference: "推断",
};

const EVIDENCE_TONE: Record<EvidenceClass, string> = {
  experience: "text-action",
  project: "text-cobalt",
  self_reported: "text-ink-secondary",
  learning: "text-warning",
  insufficient: "text-ink-muted",
  conflict: "text-danger",
  gap: "text-danger",
  fact: "text-ink-secondary",
  inference: "text-ink-secondary",
};

export function EvidenceClassLabel({ value, children, className }: { value: EvidenceClass; children?: ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 text-12 font-semibold whitespace-nowrap before:h-[5px] before:w-[5px] before:rounded-tag before:bg-current",
        EVIDENCE_TONE[value],
        className,
      )}
      data-class={value}
    >
      {children ?? EVIDENCE_LABEL[value]}
    </span>
  );
}

export function ReviewLabel({ value }: { value: string }) {
  const view = value === "verified"
    ? { label: "已核验", tone: "green" as StatusTone }
    : value === "unverified"
      ? { label: "未核验", tone: "amber" as StatusTone }
      : { label: "核验未知", tone: "gray" as StatusTone };
  return <StatusLabel label={view.label} tone={view.tone} />;
}

export function CapabilityGap({ children }: { children: ReactNode }) {
  return (
    <p className="m-0 flex items-start gap-2 rounded-control border border-line bg-surface-muted px-4 py-3 text-12 leading-normal text-ink-secondary">
      <Icon name="info" size={14} className="mt-1 text-ink-muted" />
      <span>{children}</span>
    </p>
  );
}
