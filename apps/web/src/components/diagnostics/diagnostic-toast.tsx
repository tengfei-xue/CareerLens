"use client";

import { useEffect, useRef } from "react";
import { Check } from "lucide-react";

export type DiagnosticToastState = { key: number; message: string; undo: (() => void) | null };

/* 3 秒自动消失，带「撤销」时放宽到 4.5 秒；新提示弹出时先清掉旧定时器重新计时。
   onDismiss 用 ref 读取：父组件每次渲染换一个新函数也不会把定时器重置掉。 */
export default function DiagnosticToast({ toast, onDismiss }: { toast: DiagnosticToastState | null; onDismiss: () => void }) {
  const dismiss = useRef(onDismiss);
  dismiss.current = onDismiss;
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => dismiss.current(), toast.undo ? 4500 : 3000);
    return () => window.clearTimeout(timer);
  }, [toast]);
  if (!toast) return null;
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-5 z-[70] flex justify-center px-4">
      <div className="pointer-events-auto flex items-center gap-3 rounded-xl bg-slate-900 px-4 py-2.5 text-[12.5px] font-medium text-white shadow-lg">
        <span aria-hidden="true" className="grid size-4 shrink-0 place-items-center rounded-full bg-emerald-500/20 text-emerald-400">
          <Check className="size-3" />
        </span>
        <span>{toast.message}</span>
        {toast.undo ? (
          <button
            type="button"
            onClick={toast.undo}
            className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-[#60a5fa] underline-offset-2 hover:text-white hover:underline"
          >
            撤销
          </button>
        ) : null}
      </div>
    </div>
  );
}
