/* Linear / Vercel 精工 SaaS 的共用质感：卡片、焦点卡、两种按钮与表单聚焦环各写一次，
   首页与我的背景都从这里取，不在两个页面各写死一套。 */

export const SURFACE_CARD =
  "rounded-[14px] bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]";

export const SURFACE_CARD_HOVER =
  "transition-[box-shadow,transform] duration-[180ms] hover:-translate-y-px hover:shadow-[0_4px_12px_rgba(15,23,42,0.05),0_0_0_1px_rgba(15,23,42,0.1)]";

/* 主焦点卡：白到淡蓝的斜向渐变、淡蓝微边框，顶部一条 1px 渐变高光线。 */
export const HERO_SURFACE =
  "relative overflow-hidden rounded-2xl bg-[linear-gradient(145deg,#ffffff_0%,#ffffff_62%,#f2f6ff_100%)] shadow-[0_1px_3px_rgba(15,23,42,0.04),0_0_0_1px_rgba(0,102,255,0.14)] before:absolute before:inset-x-0 before:top-0 before:h-px before:bg-[linear-gradient(90deg,rgba(0,102,255,0)_0%,rgba(0,102,255,0.45)_50%,rgba(0,102,255,0)_100%)] before:content-['']";

export const BTN_PRIMARY =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-[linear-gradient(180deg,#1474ff_0%,#0062f0_100%)] text-white shadow-[0_1px_2px_rgba(0,102,255,0.24),inset_0_1px_0_rgba(255,255,255,0.2)] transition-[background,transform] duration-[140ms] hover:-translate-y-px hover:bg-[linear-gradient(180deg,#0066ff_0%,#0052cc_100%)] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45 disabled:shadow-none";

export const BTN_GHOST =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-white text-slate-800 shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.11)] transition-[background,box-shadow] duration-[140ms] hover:bg-[#f8fafc] hover:shadow-[0_1px_2px_rgba(15,23,42,0.05),0_0_0_1px_rgba(15,23,42,0.18)] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45";

/* 线性图标统一 16px。 */
export const ICON = "size-4 shrink-0";
export const ICON_SM = "size-3.5 shrink-0";

/* 表单聚焦环：细边主蓝加一圈淡蓝光晕，不留浏览器默认的粗蓝轮廓。 */
export const SAAS_INPUT =
  "w-full rounded-lg border border-slate-900/[0.14] bg-white text-[13.5px] text-slate-900 transition-[border-color,box-shadow,background] duration-[140ms] outline-none placeholder:text-slate-400 hover:not-disabled:border-slate-900/[0.24] focus:border-[#0066ff] focus:shadow-[0_0_0_3px_rgba(0,102,255,0.14)] disabled:cursor-not-allowed disabled:bg-[#f8fafc] disabled:text-slate-400 aria-invalid:border-red-500 aria-invalid:shadow-[0_0_0_3px_rgba(239,68,68,0.12)]";

export const FIELD_LABEL = "text-[12.5px] font-medium text-slate-700";
export const FIELD_HINT = "text-[11.5px] text-slate-400";
export const REQUIRED_MARK = "text-red-500";

export const CARD_HEAD =
  "flex items-center justify-between gap-3 border-b border-slate-900/[0.06] px-5 py-3.5";
export const CARD_TITLE = "flex min-w-0 items-center gap-2 text-[14px] font-semibold tracking-tight text-slate-900";
export const CARD_BODY = "p-5";

export const TAB_LIST =
  "inline-flex rounded-lg bg-slate-200/60 p-0.5 ring-1 ring-slate-900/[0.05]";
export function tabItemClass(active: boolean): string {
  return active
    ? "rounded-[6px] bg-white px-2.5 py-1 text-[12px] font-medium text-slate-900 shadow-sm transition-all"
    : "rounded-[6px] px-2.5 py-1 text-[12px] font-medium text-slate-500 transition-all hover:text-slate-800";
}

export const CHIP =
  "rounded-md bg-slate-100/90 px-2 py-0.5 text-[11px] font-medium text-slate-600 ring-1 ring-slate-900/[0.04]";

/* 列表行悬停：整行给一层极浅的底，不靠边框区分。 */
export const ROW_HOVER = "transition-colors duration-[150ms] hover:bg-[#fafbfc]";
