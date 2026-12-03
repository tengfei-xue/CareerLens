import type { ReactNode } from "react";

export default function SettingsSection({
  description,
  actions,
}: {
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-4 flex min-w-0 flex-wrap items-center justify-between gap-x-8 gap-y-2">
      <p className="m-0 max-w-[70ch] text-13 leading-[1.6] text-ink-secondary">{description}</p>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}
