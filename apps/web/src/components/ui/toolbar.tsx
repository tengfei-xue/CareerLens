"use client";

import type { ReactNode } from "react";
import Icon from "./icon";
import styles from "./toolbar.module.css";

export function Toolbar({ children }: { children: ReactNode }) {
  return <div className={styles.toolbar}>{children}</div>;
}

export function SearchInput({ value, onChange, placeholder, label }: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  label: string;
}) {
  return (
    <div className="search">
      <Icon name="search" size={14} />
      <label className="visually-hidden" htmlFor="toolbar-search">{label}</label>
      <input id="toolbar-search" type="search" value={value} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} />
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
  return <span className={styles.toolbarSpacer} />;
}
