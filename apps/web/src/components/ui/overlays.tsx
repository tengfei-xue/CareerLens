"use client";

import { useId, useRef, type ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Dialog, DialogContent, DialogTitle } from "./shadcn/dialog";
import { SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "./shadcn/sheet";
import { Button } from "./shadcn/button";
import { cn } from "./lib/utils";
import Icon from "./icon";
import { chooseFocusReturnTarget, rememberFocusOpener, type FocusReturnTarget } from "../../lib/focus-return";

export default function SideDrawer({
  open,
  title,
  kicker,
  caption,
  children,
  footer,
  onClose,
  labelledBy,
  wide = false,
}: {
  open: boolean;
  title: ReactNode;
  /** 标题上方的小字层级（类型标签），不参与标题的语义层级。 */
  kicker?: ReactNode;
  caption?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  onClose: () => void;
  labelledBy?: string;
  wide?: boolean;
}) {
  const focusReturnRef = useRef<FocusReturnTarget | null>(null);
  return (
    <DialogPrimitive.Root open={open} onOpenChange={(next) => { if (!next) onClose(); }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay
          className={cn(
            "fixed inset-0 z-30 bg-overlay-soft",
            "data-[state=open]:animate-in data-[state=open]:fade-in-0",
            "data-[state=closed]:animate-out data-[state=closed]:fade-out-0",
          )}
        />
        <DialogPrimitive.Content
          {...(labelledBy ? { "aria-labelledby": labelledBy } : {})}
          className={cn(
            "fixed inset-y-0 right-0 z-31 flex w-full flex-col bg-paper shadow-drawer outline-none",
            wide ? "max-w-[900px]" : "max-w-[520px]",
            "data-[state=open]:animate-in data-[state=open]:slide-in-from-right data-[state=open]:duration-300",
            "data-[state=closed]:animate-out data-[state=closed]:slide-out-to-right data-[state=closed]:duration-200",
          )}
          onOpenAutoFocus={(event) => {
            // 打开时记下触发控件；焦点移到抽屉里第一个可操作元素。
            event.preventDefault();
            rememberFocusOpener(focusReturnRef, document.activeElement);
            const root = event.currentTarget as HTMLElement | null;
            root?.querySelector<HTMLElement>("button:not([disabled]), a[href], input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex='-1'])")?.focus();
          }}
          onCloseAutoFocus={(event) => {
            /* 触发抽屉的菜单项会在抽屉打开时随菜单收起（「管理」里的「编辑内容」），
               直接把焦点还给它只会落空。与 ConfirmDialog 一致：还不开时退回它所在的折叠菜单标题。 */
            event.preventDefault();
            const opener = focusReturnRef.current as HTMLElement | null;
            const fallback = opener?.closest("details")?.querySelector("summary") ?? null;
            const target = chooseFocusReturnTarget(
              focusReturnRef,
              document.activeElement,
              document.body,
              (element) => element.isConnected && (element as HTMLElement).getClientRects().length > 0,
              fallback,
            );
            target?.focus();
          }}
        >
          <SheetHeader className="flex-row items-start justify-between gap-4 border-b border-line-quiet pr-4 pb-4">
            <div className="min-w-0">
              {kicker ? <div className="mb-1 text-[11.5px] font-medium tracking-wide text-[#0066ff]">{kicker}</div> : null}
              <SheetTitle {...(labelledBy ? { id: labelledBy } : {})} className="text-16 leading-tight">
                {title}
              </SheetTitle>
              {caption ? (
                <SheetDescription asChild className="mt-1 text-12 leading-[1.55]">
                  <div>{caption}</div>
                </SheetDescription>
              ) : null}
            </div>
            <DialogPrimitive.Close asChild>
              <Button variant="icon" aria-label="关闭" className="-mr-2 -mt-1">
                <Icon name="close" />
              </Button>
            </DialogPrimitive.Close>
          </SheetHeader>
          <div className="flex-1 overflow-auto p-5">{children}</div>
          {footer ? (
            <SheetFooter className="flex-row flex-wrap items-center justify-between gap-3 border-t border-line-quiet px-5 py-4">
              {footer}
            </SheetFooter>
          ) : null}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  cancelLabel = "取消",
  danger = false,
  busy = false,
  confirmDisabled = false,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: ReactNode;
  children: ReactNode;
  confirmLabel: ReactNode;
  cancelLabel?: ReactNode;
  danger?: boolean;
  busy?: boolean;
  confirmDisabled?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const cancelRef = useRef<HTMLButtonElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const focusReturnRef = useRef<FocusReturnTarget | null>(null);
  const bodyId = useId();
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => { if (!next && !busy) onClose(); }}
    >
      <DialogContent
        showCloseButton={false}
        /* 说明正文才是这段确认的理由。以前用一条隐藏的描述重复了一遍标题，
           读屏会把标题念两遍，而真正的说明反而读不到。 */
        aria-describedby={bodyId}
        className="max-h-[calc(100vh-4rem)] gap-2 overflow-y-auto"
        onEscapeKeyDown={(event) => { if (busy) event.preventDefault(); }}
        onInteractOutside={(event) => { if (busy) event.preventDefault(); }}
        onOpenAutoFocus={(event) => {
          // The previous hand-rolled layer focused the first tabbable control.
          // Keep cancel as the safe default so confirm is never auto-focused.
          event.preventDefault();
          rememberFocusOpener(focusReturnRef, document.activeElement);
          openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
          cancelRef.current?.focus();
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          const opener = openerRef.current;
          openerRef.current = null;
          /* 触发控件可能在浮层打开时被隐藏（点完「导出」后菜单收起）。
             这时把焦点还给同一折叠菜单的标题，而不是丢回页面顶部。 */
          const fallback = opener?.closest("details")?.querySelector("summary") ?? null;
          const target = chooseFocusReturnTarget(
            focusReturnRef,
            document.activeElement,
            document.body,
            (element) => element.isConnected && (element as HTMLElement).getClientRects().length > 0,
            fallback,
          );
          target?.focus();
        }}
      >
        <div className="min-w-0">
          <DialogTitle>{title}</DialogTitle>
        </div>
        <div className="min-w-0 text-14 leading-normal text-ink-secondary [&_p]:m-0" id={bodyId}>{children}</div>
        <div className="mt-3 flex justify-end gap-2">
          <Button ref={cancelRef} variant="secondary" type="button" onClick={onClose} disabled={busy}>
            {cancelLabel}
          </Button>
          <Button
            variant={danger ? "destructive-solid" : "default"}
            type="button"
            onClick={onConfirm}
            disabled={busy || confirmDisabled}
          >
            {busy ? (
              <>
                <span className="w-3 h-3 rounded-full border-2 border-current border-r-transparent animate-spin" aria-hidden="true" />
                处理中…
              </>
            ) : (
              confirmLabel
            )}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
