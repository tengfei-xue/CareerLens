"use client";

import { useRef, useState } from "react";
import { ConfirmDialog } from "./ui/overlays";
import { cn } from "./ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY } from "./ui/saas-surface";

const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

/* 报告详情页页头的整份导入入口。计数由外层与三个 Tab 共用，
   这里不再维护独立计数，避免切换 Tab 后按钮状态和「建议行动」对不上。 */
export default function ReportPlanAction({
  joinedCount,
  totalCount,
  busy = false,
  onImportRemaining,
  onRemoveAll,
}: {
  joinedCount: number | null;
  totalCount: number;
  busy?: boolean;
  onImportRemaining: () => Promise<boolean>;
  onRemoveAll: () => Promise<boolean>;
}) {
  const lock = useRef(false);
  const [pending, setPending] = useState<"import" | "remove" | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);

  if (totalCount === 0) return null;

  const joined = joinedCount ?? 0;
  const allJoined = joinedCount !== null && joined >= totalCount;
  const remaining = Math.max(0, totalCount - joined);
  const disabled = busy || pending !== null;
  const label = pending === "import"
    ? "正在加入…"
    : pending === "remove"
      ? "正在移出…"
      : allJoined
        ? "已全部加入"
        : joined > 0
          ? `加入剩余 ${remaining} 项`
          : "加入每日安排";

  async function importRemaining() {
    if (lock.current || busy) return;
    lock.current = true;
    setPending("import");
    try {
      await onImportRemaining();
    } finally {
      lock.current = false;
      setPending(null);
    }
  }

  async function removeAll() {
    if (lock.current || busy) return;
    lock.current = true;
    setPending("remove");
    try {
      if (await onRemoveAll()) setConfirmOpen(false);
    } finally {
      lock.current = false;
      setPending(null);
    }
  }

  return (
    <>
      <button
        type="button"
        disabled={disabled}
        title={allJoined ? "点击可从每日安排移出全部练习" : undefined}
        className={cn(
          allJoined
            ? cn(BTN_GHOST, "h-[33px] px-3.5 text-[12.5px] font-medium text-slate-600", FOCUS_RING)
            : cn(BTN_PRIMARY, "h-[33px] px-3.5 text-[12.5px] font-medium", FOCUS_RING),
        )}
        onClick={() => {
          if (allJoined) setConfirmOpen(true);
          else void importRemaining();
        }}
      >
        {label}
      </button>
      <ConfirmDialog
        open={confirmOpen}
        title={`从每日安排移出全部 ${totalCount} 项？`}
        confirmLabel={pending === "remove" ? "正在移出…" : "移出全部"}
        danger
        busy={pending === "remove"}
        onConfirm={() => void removeAll()}
        onClose={() => setConfirmOpen(false)}
      >
        <p>这些练习会从每日安排中移除，之后仍可从这份报告重新加入。</p>
      </ConfirmDialog>
    </>
  );
}
