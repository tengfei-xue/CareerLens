import type { ReactNode } from "react";

export default function SettingsSection({
  description,
  actions,
  status,
}: {
  description?: ReactNode;
  actions?: ReactNode;
  status?: ReactNode;
}) {
  const side = actions || status ? (
    <div className="flex flex-none flex-col items-end gap-1.5">
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      {status ? <p className="m-0 text-12 leading-[1.55] text-ink-muted">{status}</p> : null}
    </div>
  ) : null;
  return (
    <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-8 gap-y-2">
      <p className="m-0 max-w-[70ch] text-13 leading-[1.6] text-ink-secondary">{description}</p>
      {side}
    </div>
  );
}
