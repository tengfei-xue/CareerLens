"use client";

import type { ReactNode } from "react";
import { cn } from "../ui/lib/utils";
import { FIELD_HINT, FIELD_LABEL, REQUIRED_MARK } from "../ui/saas-surface";

/* 字数计数：达到 90% 变琥珀，满额变红。 */
export function counterTone(length: number, max: number): string {
  if (length >= max) return "font-medium text-red-500";
  if (length >= Math.floor(max * 0.9)) return "font-medium text-amber-600";
  return "text-slate-400";
}

export function Field({
  label,
  htmlFor,
  required = false,
  count,
  max,
  hint,
  error,
  children,
}: {
  label: ReactNode;
  htmlFor?: string;
  required?: boolean;
  count?: number;
  max?: number;
  hint?: ReactNode;
  error?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="min-w-0">
      <div className="mb-1.5 flex items-center justify-between gap-3">
        <label className={FIELD_LABEL} htmlFor={htmlFor}>
          {label}
          {required ? <span className={REQUIRED_MARK}> *</span> : null}
        </label>
        {typeof count === "number" && max ? (
          <span className={cn("text-[11px] tabular-nums", counterTone(count, max))}>
            {count} / {max}
          </span>
        ) : null}
      </div>
      {children}
      {error ? <p className="m-0 mt-1 text-[11.5px] text-red-500">{error}</p> : null}
      {!error && hint ? <p className={`m-0 mt-1 ${FIELD_HINT}`}>{hint}</p> : null}
    </div>
  );
}

/* 抽屉底部左侧的说明：有禁用原因时写原因，否则提示是否有未保存的修改。 */
export function FooterHint({ reason, dirty, idle }: { reason: string | null; dirty: boolean; idle: string }) {
  if (reason) {
    return (
      <span className={cn("min-w-0 text-[12px]", reason.startsWith("结束时间") || reason.startsWith("内容超出") ? "text-red-500" : "text-slate-400")}>
        {reason}
      </span>
    );
  }
  return dirty ? (
    <span className="min-w-0 text-[12px] font-medium text-amber-600">● 有未保存的修改</span>
  ) : (
    <span className="min-w-0 text-[12px] text-slate-400">{idle}</span>
  );
}
