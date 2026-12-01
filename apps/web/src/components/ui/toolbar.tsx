"use client";

import type { ReactNode } from "react";
import Icon from "./icon";
import { Input } from "./shadcn";
import { cn } from "./lib/utils";

export function Toolbar({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("toolbar", className)}>{children}</div>;
}

export function SearchInput({ value, onChange, placeholder, label, fluid = false }: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  label: string;
  fluid?: boolean;
}) {
  return (
    <div className={cn("search", fluid && "is-fluid")}>
      <Icon name="search" size={14} />
      <label className="visually-hidden" htmlFor="toolbar-search">{label}</label>
      <Input
        id="toolbar-search"
        type="search"
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        className="h-auto border-0 bg-transparent px-0 text-12 shadow-none focus-visible:ring-0"
      />
    </div>
  );
}

export function FilterSelect({ label, value, onChange, options }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<{ value: string; label: string }>;
}) {
  const id = `filter-${label.replace(/\s+/g, "-")}`;
  return (
    <>
      <label className="visually-hidden" htmlFor={id}>{label}</label>
      <select id={id} className="filter-select" value={value} onChange={(event) => onChange(event.target.value)}>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>
    </>
  );
}

export function ToolbarSpacer() {
  return <span className="toolbar-spacer" />;
}
