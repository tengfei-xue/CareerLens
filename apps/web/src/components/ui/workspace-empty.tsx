import type { ReactNode } from "react";

/**
 * Page-level empty state. Left side answers "what is this page and what do I do
 * now"; the right side states what will appear here once there is data, so the
 * page carries information instead of a block of text above a screen of nothing.
 */
export default function WorkspaceEmpty({
  title,
  description,
  action,
  secondary,
  preview,
  className,
}: {
  title: ReactNode;
  description: ReactNode;
  action?: ReactNode;
  secondary?: ReactNode;
  preview?: { title: string; detail: string }[];
  className?: string;
}) {
  return (
    <div
      className={`grid min-w-0 items-start gap-x-16 gap-y-8 border-t border-line pt-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,380px)] ${className ?? ""}`}
    >
      <div className="min-w-0 max-w-[56ch]">
        <h2 className="m-0 text-20 leading-[1.3] font-(--weight-title) tracking-[-0.012em] text-ink [overflow-wrap:anywhere]">{title}</h2>
        <p className="m-0 mt-2.5 text-13 leading-[1.7] text-ink-secondary">{description}</p>
        {action || secondary ? (
          <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-2">
            {action}
            {secondary}
          </div>
        ) : null}
      </div>
      {preview?.length ? (
        <div className="min-w-0 lg:border-l lg:border-line-quiet lg:pl-10">
          <h3 className="m-0 text-11 font-(--weight-section) tracking-[0.08em] text-ink-muted uppercase">完成后会看到</h3>
          <ul className="m-0 mt-3 grid list-none gap-0 p-0">
            {preview.map((item) => (
              <li className="min-w-0 border-b border-line-quiet py-3 first:pt-0 last:border-b-0" key={item.title}>
                <strong className="block text-13 font-(--weight-control) text-ink">{item.title}</strong>
                <span className="mt-0.5 block text-12 leading-[1.6] text-ink-secondary">{item.detail}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
