"use client";

import { TextField, TextAreaField } from "../ui/form";
import type { PlanBudget } from "../../lib/research-api";

export function SourceField({ id, value, onChange, disabled }: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  return (
    <TextAreaField
      id={id}
      label="来源地址"
      hint="每行一个，最多 3 个。请从资料库里选链接，目前只支持 GitHub 上固定版本的 Markdown（.md）文件。"
      value={value}
      maxLength={6150}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
      placeholder={"https://raw.githubusercontent.com/…/README.md"}
      className="font-mono text-12"
    />
  );
}

export function QuestionsField({ id, label, hint, values, onChange, disabled, placeholder }: {
  id: string;
  label: string;
  hint: string;
  values: string[];
  onChange: (value: string[]) => void;
  disabled?: boolean;
  placeholder?: string;
}) {
  return (
    <TextAreaField
      id={id}
      label={label}
      hint={hint}
      rows={Math.max(4, values.length + 1)}
      value={values.join("\n")}
      maxLength={4007}
      disabled={disabled}
      placeholder={placeholder}
      onChange={(event) => onChange(event.target.value.split("\n"))}
    />
  );
}

export function BudgetFields({ value, onChange, prefix, disabled }: {
  value: PlanBudget;
  onChange: (value: PlanBudget) => void;
  prefix: string;
  disabled?: boolean;
}) {
  return (
    <div className="grid grid-cols-2 gap-4 [&>*]:min-w-0 max-md:grid-cols-1">
      <TextField
        id={`${prefix}-results`}
        label="最多找几条资料（1–10）"
        type="number"
        min={1}
        max={10}
        step={1}
        value={value.max_results}
        disabled={disabled}
        onChange={(event) => onChange({ ...value, max_results: event.target.valueAsNumber })}
      />
      <TextField
        id={`${prefix}-timeout`}
        label="单次等待上限（秒，1–1200）"
        type="number"
        min={1}
        max={1200}
        step={1}
        value={value.timeout_seconds}
        disabled={disabled}
        onChange={(event) => onChange({ ...value, timeout_seconds: event.target.valueAsNumber })}
      />
      <p className="m-0 text-ink-muted text-12 leading-[1.55] col-[1/-1] max-md:col-auto">资料只查一轮；超出上限会停止，并在报告里写明没覆盖到的部分。</p>
    </div>
  );
}
