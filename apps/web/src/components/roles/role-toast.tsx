"use client";

import { useEffect, useRef } from "react";
import { CheckCircle2 } from "lucide-react";

export type RoleToastState = { key: number; message: string; undo: (() => void) | null };

export default function RoleToast({ toast, onDismiss }: { toast: RoleToastState | null; onDismiss: () => void }) {
  /* 定时器只认「哪一条提示」：新提示弹出时清掉旧定时器重新计时。
     onDismiss 用 ref 读取，避免父组件每次渲染换一个新函数把定时器重置掉。 */
  const dismiss = useRef(onDismiss);
  dismiss.current = onDismiss;
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => dismiss.current(), toast.undo ? 4500 : 3000);
    return () => window.clearTimeout(timer);
  }, [toast]);
  if (!toast) return null;
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-6 z-50 flex justify-center px-4">
      <div className="pointer-events-auto flex items-center gap-2.5 rounded-full bg-slate-900 px-4 py-2 text-[12.5px] font-medium text-white shadow-lg">
        <CheckCircle2 className="size-3.5 shrink-0 text-emerald-400" />
        <span>{toast.message}</span>
        {toast.undo ? (
          <button type="button" onClick={toast.undo} className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-[#60a5fa] underline-offset-2 hover:text-white hover:underline">
            撤销
          </button>
        ) : null}
      </div>
    </div>
  );
}
