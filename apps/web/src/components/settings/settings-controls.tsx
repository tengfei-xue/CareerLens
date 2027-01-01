"use client";

import { BTN_PRIMARY, SAAS_INPUT } from "../ui/saas-surface";
import { cn } from "../ui/lib/utils";

export const CARD = "rounded-[16px] bg-white shadow-[0_2px_6px_rgba(15,23,42,0.03),0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]";
export const BTN_SECONDARY = "inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-900/[0.13] bg-white text-[13px] font-medium text-slate-800 transition-colors duration-[140ms] hover:bg-[#f8fafc] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45";
const TOGGLE = "relative h-[22px] w-[38px] shrink-0 cursor-pointer rounded-full border-0 bg-slate-300 p-0.5 transition-colors duration-[160ms] after:block after:size-[18px] after:rounded-full after:bg-white after:shadow-[0_1px_2px_rgba(15,23,42,0.2)] after:transition-transform after:duration-[160ms] after:content-[''] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45";
const TOGGLE_ON = "bg-[#0066ff] after:translate-x-4";
export const HINT = "text-[12.5px] leading-[1.6] text-slate-500";
export const HAIRLINE = "border-slate-900/[0.06]";
/* divide-y 只给宽度，颜色退回 currentColor（近黑）；必须显式配 divide-* 才不会出黑线。 */
export const DIVIDE = "divide-slate-900/[0.06]";
/* SAAS_INPUT 不带水平内边距；统一在这里补上，否则输入的文字会贴着左边框。 */
export const INPUT = cn(SAAS_INPUT, "border-slate-900/[0.12]", "px-3");
/* 无改动时的保存按钮：中性灰，不用「发淡的蓝块」。 */
const BTN_SAVE_IDLE = "bg-none bg-slate-100 text-slate-400 shadow-none ring-1 ring-inset ring-slate-900/[0.06] hover:translate-y-0 hover:bg-slate-100 disabled:opacity-100";

export function SaveButton({ idle, busy, onClick }: { idle: boolean; busy: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={busy || idle}
      className={cn(BTN_PRIMARY, "h-9 shrink-0 px-5 text-[13px] font-medium", idle && BTN_SAVE_IDLE)}
    >
      {busy ? "正在保存…" : "保存"}
    </button>
  );
}

export function Toggle({ checked, onChange, label, disabled }: {
  checked: boolean; onChange: (next: boolean) => void; label: string; disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(TOGGLE, checked && TOGGLE_ON)}
    />
  );
}
