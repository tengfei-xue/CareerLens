"use client";

import { createContext, useContext, useEffect, useRef } from "react";
import { CheckCircle2 } from "lucide-react";

/* 三个面板共用一条保存反馈通道：Toast 挂在壳上，滚到哪里都看得见。 */
export const SettingsToastContext = createContext<(message: string) => void>(() => {});
export function useSettingsToast() { return useContext(SettingsToastContext); }

export type SettingsToastState = { key: number; message: string };

/* 全局轻量反馈：固定在视口顶部居中，页面滚到哪里都能立刻看到。
   2.5 秒自动淡出；新提示弹出时清掉旧定时器重新计时。 */
export default function SettingsToast({ toast, onDismiss }: { toast: SettingsToastState | null; onDismiss: () => void }) {
  const dismiss = useRef(onDismiss);
  dismiss.current = onDismiss;
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => dismiss.current(), 2500);
    return () => window.clearTimeout(timer);
  }, [toast]);
  if (!toast) return null;
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed top-6 left-1/2 z-[80] -translate-x-1/2 px-4">
      <div className="flex items-center gap-2 rounded-full bg-slate-900 px-4 py-2 text-[12.5px] font-medium text-white shadow-[0_8px_24px_rgba(15,23,42,0.18)]">
        <CheckCircle2 className="size-3.5 shrink-0 text-emerald-400" aria-hidden="true" />
        <span className="whitespace-nowrap">{toast.message}</span>
      </div>
    </div>
  );
}
