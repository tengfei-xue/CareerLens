const STEPS = ["设置产出与时间", "确认任务方案", "开始执行"];

export default function PreparationSteps({ current, compact = false }: { current: 1 | 2 | 3; compact?: boolean }) {
  return (
    <ol
      className={`m-0 flex list-none flex-wrap items-center gap-x-2.5 gap-y-1.5 p-0 ${compact ? "" : "mb-5"}`}
      aria-label={`准备流程：第 ${current} 步，共 3 步`}
    >
      {STEPS.map((label, index) => {
        const step = index + 1;
        const done = step < current;
        const active = step === current;
        return (
          <li key={label} className="flex min-w-0 items-center gap-x-2.5" aria-current={active ? "step" : undefined}>
            {index > 0 ? <span aria-hidden="true" className="text-11 text-ink-muted">/</span> : null}
            <span className="flex min-w-0 items-center gap-1.5">
              <span
                aria-hidden="true"
                className={`grid size-4 flex-none place-items-center rounded-full text-10 tabular-nums ${active ? "bg-action text-paper" : done ? "bg-action-tint text-action" : "bg-surface-muted text-ink-muted"}`}
              >
                {done ? "✓" : step}
              </span>
              <span className={`truncate text-12 ${active ? "font-(--weight-section) text-ink" : done ? "text-ink-secondary" : "text-ink-muted"}`}>
                {label}
              </span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
