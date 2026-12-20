"use client";

import { useEffect, useRef } from "react";

export type SourcesToastState = { key: number; message: string; undo: (() => void) | null };

/* 底部居中提示：2.8 秒自动消失，带「撤销」时放宽到 4.5 秒。
   新提示弹出时先清掉旧定时器；onDismiss 用 ref 读取，父组件每次渲染换新函数
   也不会把计时器重置掉。 */
export default function SourcesToast({ toast, onDismiss }: { toast: SourcesToastState | null; onDismiss: () => void }) {
  const dismiss = useRef(onDismiss);
  dismiss.current = onDismiss;
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => dismiss.current(), toast.undo ? 4500 : 2800);
    return () => window.clearTimeout(timer);
  }, [toast]);
  if (!toast) return null;
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-6 z-[120] flex justify-center px-4">
      <div className="pointer-events-auto flex items-center gap-3 rounded-[9px] bg-[#0f172a] px-[15px] py-[9px] text-[13px] font-medium text-white shadow-[0_8px_24px_rgba(15,23,42,0.2)]">
        <span>{toast.message}</span>
        {toast.undo ? (
          <button
            type="button"
            onClick={toast.undo}
            className="cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-[#60a5fa] underline-offset-2 hover:underline"
          >
            撤销
          </button>
        ) : null}
      </div>
    </div>
  );
}
