/* 首页视觉基线（Linear / Vercel 精工 SaaS）。原型里的卡片、焦点卡与两种按钮在这里各写一次，
   各组件只引用常量：同一种质感在全页不会出现第二套写法。 */

export const SURFACE_CARD =
  "rounded-[14px] bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.06)]";

export const SURFACE_CARD_HOVER =
  "transition-[box-shadow,transform] duration-[180ms] hover:-translate-y-px hover:shadow-[0_4px_12px_rgba(15,23,42,0.05),0_0_0_1px_rgba(15,23,42,0.1)]";

/* 主焦点卡：白到淡蓝的斜向渐变、淡蓝微边框，顶部一条 1px 渐变高光线。 */
export const HERO_SURFACE =
  "relative overflow-hidden rounded-2xl bg-[linear-gradient(145deg,#ffffff_0%,#ffffff_62%,#f2f6ff_100%)] shadow-[0_1px_3px_rgba(15,23,42,0.04),0_0_0_1px_rgba(0,102,255,0.14)] before:absolute before:inset-x-0 before:top-0 before:h-px before:bg-[linear-gradient(90deg,rgba(0,102,255,0)_0%,rgba(0,102,255,0.45)_50%,rgba(0,102,255,0)_100%)] before:content-['']";

export const BTN_PRIMARY =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-[linear-gradient(180deg,#1474ff_0%,#0062f0_100%)] text-white shadow-[0_1px_2px_rgba(0,102,255,0.24),inset_0_1px_0_rgba(255,255,255,0.2)] transition-[background,transform] duration-[140ms] hover:-translate-y-px hover:bg-[linear-gradient(180deg,#0066ff_0%,#0052cc_100%)]";

export const BTN_GHOST =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-white text-slate-800 shadow-[0_1px_2px_rgba(15,23,42,0.04),0_0_0_1px_rgba(15,23,42,0.11)] transition-[background,box-shadow] duration-[140ms] hover:bg-[#f8fafc] hover:shadow-[0_1px_2px_rgba(15,23,42,0.05),0_0_0_1px_rgba(15,23,42,0.18)]";

/* 线性图标统一 16px。 */
export const ICON = "size-4 shrink-0";
