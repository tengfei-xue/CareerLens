"use client";

import { useCallback, useRef, useState } from "react";
import { ConfirmDialog } from "./overlays";

export type ConfirmRequest = {
  title: string;
  description?: string;
  confirmLabel: string;
  cancelLabel?: string;
  danger?: boolean;
};

/* 一个产品只能有一套确认交互。浏览器原生 confirm 在部分环境里会被直接
   拦掉，而且标题栏、按钮和字体都不受产品控制，和自己的对话框并排出现时
   用户会以为是两种东西。 */
export function useConfirm() {
  const [request, setRequest] = useState<ConfirmRequest | null>(null);
  const pending = useRef<((confirmed: boolean) => void) | null>(null);

  const confirm = useCallback((next: ConfirmRequest) => new Promise<boolean>((resolve) => {
    pending.current?.(false);
    pending.current = resolve;
    setRequest(next);
  }), []);

  const settle = useCallback((confirmed: boolean) => {
    const resolve = pending.current;
    pending.current = null;
    setRequest(null);
    resolve?.(confirmed);
  }, []);

  const dialog = (
    <ConfirmDialog
      open={request !== null}
      title={request?.title ?? ""}
      confirmLabel={request?.confirmLabel ?? "确认"}
      cancelLabel={request?.cancelLabel ?? "取消"}
      danger={request?.danger ?? false}
      onConfirm={() => settle(true)}
      onClose={() => settle(false)}
    >
      {request?.description ?? ""}
    </ConfirmDialog>
  );

  return { confirm, dialog };
}