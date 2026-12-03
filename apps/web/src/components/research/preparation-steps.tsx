const STEPS = ["设置产出与时间", "确认任务方案", "开始执行"];

export default function PreparationSteps({ current, compact = false }: { current: 1 | 2 | 3; compact?: boolean }) {
  return (
    <ol
      className={`m-0 grid list-none grid-cols-3 gap-0 p-0 ${compact ? "" : "mb-5"}`}
      aria-label={`准备流程：第 ${current} 步，共 3 步`}
    >
      {STEPS.map((label, index) => {
        const step = index + 1;
        const done = step < current;
        const active = step === current;
        return (
          <li
            key={label}
            aria-current={active ? "step" : undefined}
            className={`min-w-0 border-t-2 pt-2.5 ${active ? "border-action" : done ? "border-action/40" : "border-line"}`}
          >
            <span className={`block text-11 tabular-nums ${active ? "text-action-text" : "text-ink-muted"}`}>
              {step} / 3
            </span>
            <span className={`mt-0.5 block truncate text-12 ${active ? "font-(--weight-section) text-ink" : "text-ink-muted"}`}>
              {label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
