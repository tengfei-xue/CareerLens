import { cn } from "../ui/lib/utils";
import { BTN_GHOST, BTN_PRIMARY, SAAS_INPUT } from "../ui/saas-surface";

/* 我的资料是白底平面文档流：模块之间只靠 1px 细线与留白分层，不套卡片、不加阴影。
   颜色取自原型（#0f172a / #475569 / #64748b、#0066ff），按钮与输入框复用
   saas-surface 里已经定好的那一套，不在这里再写死一份。 */

/* 柔和聚焦环：细边主蓝 + 一圈淡蓝光晕，压过全局的 2px 蓝色轮廓。 */
export const FOCUS_RING =
  "focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(0,102,255,0.14)]";

export const HAIRLINE = "border-slate-900/[0.08]";

export const ROW =
  "flex flex-col items-stretch justify-between gap-3 rounded-[6px] md:flex-row md:items-start md:gap-6 border-b border-slate-900/[0.08] px-2 py-4 -mx-2 transition-colors hover:bg-[#f8fafc]";
export const ROW_TITLE = "text-[14.5px] font-semibold text-[#0f172a] [overflow-wrap:anywhere]";
export const ROW_DESC = "mt-1 text-[13px] leading-[1.5] text-[#475569] [overflow-wrap:anywhere]";
export const ROW_META = "mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-[#64748b]";
export const ROW_ACTIONS = "flex flex-wrap items-center gap-1.5 pt-0.5 md:shrink-0";

export const TAG =
  "inline-flex h-5 shrink-0 items-center rounded-[5px] px-[7px] text-[11.5px] font-medium whitespace-nowrap";
export const TAG_BLUE = cn(TAG, "bg-[#eff6ff] text-[#0066ff]");
export const TAG_AMBER = cn(TAG, "bg-[#fffbeb] text-[#d97706]");
export const TAG_RED = cn(TAG, "bg-[#fef2f2] text-[#dc2626]");

export const BTN_PRIMARY_SM = cn(
  BTN_PRIMARY,
  "h-[34px] shrink-0 cursor-pointer px-3.5 text-[13px] font-medium",
  FOCUS_RING,
);
export const BTN_SECONDARY_SM = cn(
  BTN_GHOST,
  "h-[29px] shrink-0 cursor-pointer px-2.5 text-[12.5px] font-medium",
  FOCUS_RING,
);
export const BTN_TEXT = cn(
  "inline-flex h-[29px] shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-[7px] border-0 bg-transparent px-2.5 text-[12.5px] font-medium text-[#475569] transition-colors hover:bg-[#f1f5f9] hover:text-[#0f172a] disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-45",
  FOCUS_RING,
);
export const BTN_TEXT_DANGER = cn(BTN_TEXT, "text-[#dc2626] hover:bg-[#fef2f2] hover:text-[#dc2626]");
export const BTN_SAVED =
  "inline-flex h-[29px] shrink-0 items-center justify-center rounded-[7px] border border-[#0066ff]/25 bg-[#eff6ff] px-2.5 text-[12.5px] font-medium text-[#0066ff]";

export const SELECT = cn(
  SAAS_INPUT,
  /* w-full 会把两个下拉撑满半行；用字段宽度 + max-width 收住。 */
  "h-8 w-[180px] max-w-full cursor-pointer appearance-none py-0 pr-7 pl-2.5 text-[13px]",
  FOCUS_RING,
);
export const SEARCH_INPUT = cn(SAAS_INPUT, "h-8 py-0 pr-2.5 pl-8 text-[13px]", FOCUS_RING);
export const TEXT_INPUT = cn(SAAS_INPUT, "px-3 py-2 text-[13.5px]", FOCUS_RING);
export const TEXTAREA = cn(
  SAAS_INPUT,
  "min-h-[136px] resize-y px-3 py-2.5 text-[13.5px] leading-[1.55]",
  FOCUS_RING,
);

export const EMPTY = "py-12 text-center text-[13.5px] text-[#64748b]";

/* 下拉箭头自绘：浏览器自带箭头会压住文字。 */
export const SELECT_ARROW =
  "pointer-events-none absolute top-1/2 right-2 size-3.5 -translate-y-1/2 text-[#64748b]";
