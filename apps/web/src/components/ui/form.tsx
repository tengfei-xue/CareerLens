"use client";

import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import styles from "./form.module.css";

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
    <div className={styles.field}>
      <label className={styles.fieldLabel} htmlFor={id}>{label}</label>
      {hint ? <p className={styles.fieldHint} id={hintId}>{hint}</p> : null}
      {children}
      {error ? <p className={styles.fieldError} role="alert">{error}</p> : null}
    </div>
  );
}

export function TextField({ label, hint, error, id, ...rest }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode;
} & InputHTMLAttributes<HTMLInputElement>) {
  const ids = useFieldId(id, Boolean(hint));
  return (
    <FieldShell id={ids.id} label={label} hint={hint} hintId={ids.hintId} error={error}>
      <input id={ids.id} aria-describedby={ids.hintId} aria-invalid={error ? true : undefined} {...rest} />
    </FieldShell>
  );
}

export function TextAreaField({ label, hint, error, id, ...rest }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode;
} & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const ids = useFieldId(id, Boolean(hint));
  return (
    <FieldShell id={ids.id} label={label} hint={hint} hintId={ids.hintId} error={error}>
      <textarea id={ids.id} aria-describedby={ids.hintId} aria-invalid={error ? true : undefined} {...rest} />
    </FieldShell>
  );
}

export function SelectField({ label, hint, error, id, children, ...rest }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode; children: ReactNode;
} & SelectHTMLAttributes<HTMLSelectElement>) {
  const ids = useFieldId(id, Boolean(hint));
  return (
    <FieldShell id={ids.id} label={label} hint={hint} hintId={ids.hintId} error={error}>
      <select id={ids.id} aria-describedby={ids.hintId} {...rest}>{children}</select>
    </FieldShell>
  );
}

export function CheckboxRow({ checked, onChange, disabled, children }: {
  checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean; children: ReactNode;
}) {
  return (
    <label className={styles.checkboxRow}>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <span>{children}</span>
    </label>
  );
}

export function Switch({ checked, onChange, disabled, label }: {
  checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean; label: string;
}) {
  return (
    <button
      className={styles.switch}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
    />
  );
}
