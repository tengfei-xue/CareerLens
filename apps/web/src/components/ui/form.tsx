"use client";

import { useEffect, useId, useRef, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { Checkbox as ShadcnCheckbox, Input, Label, Switch as ShadcnSwitch, Textarea } from "./shadcn";
import { cn } from "./lib/utils";

function useFieldId(id: string | undefined, hasHint: boolean): { id: string; hintId?: string } {
  const generated = useId();
  const fieldId = id ?? generated;
  return { id: fieldId, hintId: hasHint ? `${fieldId}-hint` : undefined };
}

export function FieldShell({ id, label, hint, hintId, error, children }: {
  id: string;
  label: ReactNode;
  hint?: ReactNode;
  hintId?: string;
  error?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <Label htmlFor={id}>{label}</Label>
      {hint ? <p id={hintId} className="m-0 text-12 leading-[1.55] text-ink-muted">{hint}</p> : null}
      {children}
      {error ? <p role="alert" className="m-0 text-12 text-danger">{error}</p> : null}
    </div>
  );
}

export function TextField({ label, hint, error, id, className, ...rest }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode; className?: string;
} & InputHTMLAttributes<HTMLInputElement>) {
  const ids = useFieldId(id, Boolean(hint));
  return (
    <FieldShell id={ids.id} label={label} hint={hint} hintId={ids.hintId} error={error}>
      <Input
        id={ids.id}
        aria-describedby={ids.hintId}
        aria-invalid={error ? true : undefined}
        className={className}
        {...rest}
      />
    </FieldShell>
  );
}

export function TextAreaField({ label, hint, error, id, className, ...rest }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode; className?: string;
} & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const ids = useFieldId(id, Boolean(hint));
  return (
    <FieldShell id={ids.id} label={label} hint={hint} hintId={ids.hintId} error={error}>
      <Textarea
        id={ids.id}
        aria-describedby={ids.hintId}
        aria-invalid={error ? true : undefined}
        className={className}
        {...rest}
      />
    </FieldShell>
  );
}

/* 预填的长文本不能被框的高度裁掉：用户要能一眼看完系统带进来的内容再决定改不改。
   高度随内容撑开，同时保留右下角的手动拉伸。 */
export function AutoGrowTextarea({ value, className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    element.style.minHeight = "auto";
    element.style.minHeight = `${element.scrollHeight + 2}px`;
  }, [value]);
  return <textarea ref={ref} value={value} className={className} {...rest} />;
}

export function SelectField({ label, hint, error, id, children, className, ...rest }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode; children: ReactNode; className?: string;
} & SelectHTMLAttributes<HTMLSelectElement>) {
  const ids = useFieldId(id, Boolean(hint));
  return (
    <FieldShell id={ids.id} label={label} hint={hint} hintId={ids.hintId} error={error}>
      <div className="relative">
        <select
          id={ids.id}
          aria-describedby={ids.hintId}
          className={cn(
            "h-(--control-h) w-full min-w-0 appearance-none rounded-control border border-line-strong bg-paper px-2 pr-8 text-13 text-ink transition-[color,box-shadow] outline-none focus-visible:border-action focus-visible:ring-[3px] focus-visible:ring-(--focus-ring-color)/25 disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-ink-muted aria-invalid:border-danger",
            className,
          )}
          {...rest}
        >
          {children}
        </select>
        {/* 下拉箭头的方向本身就是提示：向右的尖角读起来像“进入下一页”，
            用户不会意识到这是一个可以展开的选择框。 */}
        <svg className="pointer-events-none absolute top-1/2 right-2 size-4 -translate-y-1/2 text-ink-muted" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </div>
    </FieldShell>
  );
}

export function CheckboxRow({ checked, onChange, disabled, children, id, name, value, label, className }: {
  checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean; children: ReactNode;
  id?: string; name?: string; value?: string; label?: string; className?: string;
}) {
  return (
    <label
      data-checked={checked ? "" : undefined}
      className={cn("flex cursor-pointer items-start gap-2 text-12 leading-[1.55] text-ink-secondary", className)}
    >
      <ShadcnCheckbox
        id={id}
        name={name}
        value={value}
        aria-label={label}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(next) => onChange(next === true)}
        className="mt-1 size-[15px] max-md:size-[18px]"
      />
      <span>{children}</span>
    </label>
  );
}

export function Switch({ checked, onChange, disabled, label, id, name }: {
  checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean; label: string;
  id?: string; name?: string;
}) {
  return (
    <ShadcnSwitch
      id={id}
      name={name}
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      checked={checked}
      onCheckedChange={onChange}
    />
  );
}
