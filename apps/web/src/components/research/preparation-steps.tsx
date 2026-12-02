import Icon from "../ui/icon";

export default function PreparationSteps({ current }: { current: 1 | 2 | 3 }) {
  return <ol className="m-0 mb-6 flex list-none flex-wrap items-center gap-x-3 gap-y-2 p-0 text-12 text-ink-muted" aria-label="准备流程">
    {["设置产出与时间", "确认任务方案", "开始执行"].map((label, i) => <li key={label}
      className={`inline-flex items-center gap-2 ${i + 1 === current ? "font-(--weight-section) text-ink" : i + 1 < current ? "text-ink-secondary" : ""}`}
      aria-current={i + 1 === current ? "step" : undefined}>
      <span className={`inline-flex size-5 items-center justify-center rounded-full border text-11 tabular-nums ${i + 1 < current ? "border-transparent bg-action-tint text-action" : i + 1 === current ? "border-action bg-action text-white" : "border-line-strong"}`}>{i + 1 < current ? <Icon name="check" size={12} /> : i + 1}</span>
      <span>{label}</span>
      {i < 2 ? <span aria-hidden="true" className="ml-1 h-px w-10 bg-line" /> : null}
    </li>)}
  </ol>;
}
