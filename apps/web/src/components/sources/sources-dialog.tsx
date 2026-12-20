"use client";

import type { ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { BTN_SECONDARY_SM, FOCUS_RING } from "./sources-surface";

/* 资料页的两种浮层。宽度、间距、层级都按原型来：预览抽屉 540px、添加抽屉 440px，
   确认弹窗 380px 且压在抽屉之上（遮罩 60 / 抽屉 70 / 弹窗 90 / 提示 120）。 */

const OVERLAY = "fixed inset-0 z-[60] bg-[rgba(15,23,42,0.22)] data-[state=open]:animate-in data-[state=open]:fade-in-0";

export default function SourcesDrawer({ open, title, sub, narrow = false, children, footer, onClose }: {
  open: boolean;
  title: ReactNode;
  sub?: ReactNode;
  narrow?: boolean;
  children: ReactNode;
  footer?: ReactNode;
  onClose: () => void;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={(next) => { if (!next) onClose(); }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={OVERLAY} />
        <DialogPrimitive.Content
          className={cn(
            "fixed inset-y-0 right-0 z-[70] flex w-full max-w-[96vw] flex-col bg-white shadow-[-12px_0_36px_rgba(15,23,42,0.12)] outline-none",
            "data-[state=open]:animate-in data-[state=open]:slide-in-from-right data-[state=open]:duration-200",
            narrow ? "sm:w-[440px]" : "sm:w-[540px]",
          )}
        >
          <div className="flex shrink-0 items-start justify-between gap-3 border-b border-slate-900/[0.08] px-6 pt-[18px] pb-[14px]">
            <div className="min-w-0">
              <DialogPrimitive.Title className="text-[16px] leading-[1.35] font-semibold text-[#0f172a] [overflow-wrap:anywhere]">
                {title}
              </DialogPrimitive.Title>
              {sub ? (
                <DialogPrimitive.Description className="mt-0.5 font-mono text-[12px] text-[#64748b] [overflow-wrap:anywhere]">
                  {sub}
                </DialogPrimitive.Description>
              ) : (
                <DialogPrimitive.Description className="sr-only">资料详情</DialogPrimitive.Description>
              )}
            </div>
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="关闭"
                className={cn(
                  "grid size-7 shrink-0 cursor-pointer place-items-center rounded-[7px] border-0 bg-transparent text-[#64748b] transition-colors hover:bg-[#f1f5f9] hover:text-[#0f172a]",
                  FOCUS_RING,
                )}
              >
                <X className="size-4" />
              </button>
            </DialogPrimitive.Close>
          </div>
          <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
          {footer ? (
            <div className="flex shrink-0 items-center justify-between gap-2 border-t border-slate-900/[0.08] px-6 py-[14px]">
              {footer}
            </div>
          ) : null}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export function SourcesConfirmModal({ open, title, description, confirmLabel = "删除", busy = false, onConfirm, onClose }: {
  open: boolean;
  title: ReactNode;
  description: ReactNode;
  confirmLabel?: ReactNode;
  busy?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-[90] bg-[rgba(15,23,42,0.3)] data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <DialogPrimitive.Content
          className="fixed top-1/2 left-1/2 z-[95] w-[380px] max-w-[calc(100vw-32px)] -translate-x-1/2 -translate-y-1/2 rounded-[12px] bg-white p-[20px_22px] shadow-[0_16px_40px_rgba(15,23,42,0.16)] outline-none data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95"
          onEscapeKeyDown={(event) => { if (busy) event.preventDefault(); }}
          onInteractOutside={(event) => { if (busy) event.preventDefault(); }}
        >
          <DialogPrimitive.Title className="text-[15.5px] font-semibold text-[#0f172a]">{title}</DialogPrimitive.Title>
          <DialogPrimitive.Description asChild>
            <div className="mt-2 mb-[18px] text-[13px] leading-[1.55] text-[#475569]">{description}</div>
          </DialogPrimitive.Description>
          <div className="flex justify-end gap-2">
            <button type="button" className={BTN_SECONDARY_SM} disabled={busy} onClick={onClose}>取消</button>
            <button
              type="button"
              disabled={busy}
              onClick={onConfirm}
              className={cn(
                "inline-flex h-[29px] shrink-0 cursor-pointer items-center justify-center rounded-[7px] border-0 bg-[#dc2626] px-2.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#b91c1c] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45",
                FOCUS_RING,
              )}
            >
              {busy ? "正在删除…" : confirmLabel}
            </button>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
