"use client";

import { useEffect } from "react";
import { CheckCircle2 } from "lucide-react";

export type RoleToastState = { key: number; message: string; undo: (() => void) | null };

export default function RoleToast({ toast, onDismiss }: { toast: RoleToastState | null; onDismiss: () => void }) {
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(onDismiss, toast.undo ? 6000 : 3200);
    return () => window.clearTimeout(timer);
  }, [toast, onDismiss]);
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
