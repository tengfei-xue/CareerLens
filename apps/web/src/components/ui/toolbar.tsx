"use client";

import type { ReactNode } from "react";
import Icon from "./icon";
import { Input } from "./shadcn";
import { cn } from "./lib/utils";

export function Toolbar({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("flex flex-wrap items-center gap-2 mb-3", className)}>{children}</div>;
}

export function SearchInput({ value, onChange, placeholder, label, fluid = false }: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  label: string;
  fluid?: boolean;
}) {
  return (
    /* 搜索框和紧挨着的下拉、输入框是同一种东西，边界规则必须一样。
       原来只有一层 #ececf0 的灰底，落在 #f5f5f7 的画布上对比度约 1.08:1，
       看上去是一块没有形状的色斑，用户认不出这是能打字的地方。 */
    <div className={cn("flex items-center gap-2 w-[280px] h-(--control-h) px-3 rounded-control border border-line-strong bg-paper text-ink-muted transition-[color,box-shadow] focus-within:border-action focus-within:ring-[3px] focus-within:ring-(--focus-ring-color)/25 hover:border-action max-md:w-full max-md:h-(--touch-min)", fluid && "flex-1 w-auto min-w-[180px] max-w-(--measure-form)")}>
      <Icon name="search" size={14} className="inline-grid place-items-center text-inherit" />
      <label className="sr-only" htmlFor="toolbar-search">{label}</label>
      <Input
        id="toolbar-search"
        type="search"
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        className={cn("h-auto flex-1 min-w-0 border-0 outline-0 bg-transparent px-0 text-ink text-12 shadow-none focus-visible:ring-0", fluid && "text-13")}
      />
    </div>
  );
}

export function FilterSelect({ label, value, onChange, options }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<{ value: string; label: string; group?: string }>;
}) {
  const id = `filter-${label.replace(/\s+/g, "-")}`;
  return (
    <>
      <label className="sr-only" htmlFor={id}>{label}</label>
      {/* 浏览器自带的箭头会压住文字：「全部分类」被裁成「全部分类▾」叠在一起。
          改成自绘箭头并留出右侧空间，控件宽度跟着内容走。 */}
      <span className="relative inline-flex items-center">
        <select id={id} className="h-(--control-h) min-h-(--control-h) w-auto cursor-pointer appearance-none rounded-control border border-line-strong bg-paper pr-7 pl-2 text-12 text-ink transition-[color,box-shadow] outline-none hover:border-action focus-visible:border-action focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 max-md:text-16" value={value} onChange={(event) => onChange(event.target.value)}>
          {options.map((option) => option.group
            ? <optgroup key={option.value} label={option.group}><option value={option.value}>{option.label}</option></optgroup>
            : <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
        <svg className="pointer-events-none absolute right-2 size-3.5 text-ink-muted" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </span>
    </>
  );
}

export function ToolbarSpacer() {
  return <span className="flex-1" />;
}
