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
      hint="每行一个，1–3 个。目前只接受 langchain-ai/langgraph 仓库固定 commit 的 Markdown（.md）文件地址。"
      value={value}
      maxLength={6150}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
      placeholder={"https://raw.githubusercontent.com/langchain-ai/langgraph/{commit}/README.md"}
      style={{ fontFamily: "var(--font-mono)", fontSize: 12 }}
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
    <div className="form-grid">
      <TextField
        id={`${prefix}-results`}
        label="最多结果数（1–10）"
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
        label="超时秒数（1–1200）"
        type="number"
        min={1}
        max={1200}
        step={1}
        value={value.timeout_seconds}
        disabled={disabled}
        onChange={(event) => onChange({ ...value, timeout_seconds: event.target.valueAsNumber })}
      />
      <p className="field-hint form-grid-span">检索固定为 1 轮；超过限制会停止并在报告中说明未覆盖的部分。</p>
    </div>
  );
}
