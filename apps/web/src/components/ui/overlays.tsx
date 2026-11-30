"use client";

import { useEffect, useRef, type ReactNode } from "react";
import Icon from "./icon";
import styles from "./overlays.module.css";

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

function useLayerBehaviour(open: boolean, onClose: () => void, rootRef: React.RefObject<HTMLDivElement | null>) {
  const triggerRef = useRef<Element | null>(null);
  const closeRef = useRef(onClose);

  useEffect(() => { closeRef.current = onClose; }, [onClose]);

  useEffect(() => {
    if (!open) return;
    triggerRef.current = document.activeElement;
    const root = rootRef.current;
    root?.querySelector<HTMLElement>(FOCUSABLE)?.focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.stopPropagation();
        closeRef.current();
        return;
      }
      if (event.key !== "Tab" || !root) return;
      const items = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((node) => node.offsetParent !== null);
      if (!items.length) return;
      const first = items[0]!;
      const last = items[items.length - 1]!;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      if (triggerRef.current instanceof HTMLElement && triggerRef.current.isConnected) {
        triggerRef.current.focus();
      } else {
        document.querySelector<HTMLElement>("main button, main a[href]")?.focus();
      }
    };
  }, [open, rootRef]);
}

export default function SideDrawer({ open, title, caption, children, footer, onClose, labelledBy, wide }: {
  open: boolean;
  title: ReactNode;
  caption?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  onClose: () => void;
  labelledBy?: string;
  wide?: boolean;
}) {
  const rootRef = useRef<HTMLDivElement | null>(null);
  useLayerBehaviour(open, onClose, rootRef);

  if (!open) return null;
  return (
    <>
      <div className={styles.layerBackdrop} onClick={onClose} aria-hidden="true" />
      <div
        className={wide ? `${styles.drawer} ${styles.drawerWide}` : styles.drawer}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy ?? "drawer-title"}
        ref={rootRef}
      >
        <div className={styles.drawerHead}>
          <div>
            <h2 id={labelledBy ?? "drawer-title"}>{title}</h2>
            {caption ? <p>{caption}</p> : null}
          </div>
          <button className="btn btn-icon" type="button" onClick={onClose} aria-label="关闭">
            <Icon name="close" />
          </button>
        </div>
        <div className={styles.drawerBody}>{children}</div>
        {footer ? <div className={styles.drawerFoot}>{footer}</div> : null}
      </div>
    </>
  );
}

export function ConfirmDialog({ open, title, children, confirmLabel, cancelLabel = "取消", danger = false, busy = false, confirmDisabled = false, onConfirm, onClose }: {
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
  const rootRef = useRef<HTMLDivElement | null>(null);
  useLayerBehaviour(open, () => { if (!busy) onClose(); }, rootRef);

  if (!open) return null;
  return (
    <>
      <div className={styles.dialogBackdrop} onClick={busy ? undefined : onClose} aria-hidden="true" />
      <div className={styles.dialog} role="dialog" aria-modal="true" aria-labelledby="dialog-title" ref={rootRef}>
        <h2 id="dialog-title">{title}</h2>
        <div className={styles.dialogContent}>{children}</div>
        <div className={styles.dialogActions}>
          <button className="btn btn-secondary" type="button" onClick={onClose} disabled={busy}>{cancelLabel}</button>
          <button
            className={`btn ${danger ? "btn-danger-solid" : "btn-primary"}`}
            type="button"
            onClick={onConfirm}
            disabled={busy || confirmDisabled}
          >
            {busy ? <><span className={styles.spinner} aria-hidden="true" />处理中…</> : confirmLabel}
          </button>
        </div>
      </div>
    </>
  );
}
