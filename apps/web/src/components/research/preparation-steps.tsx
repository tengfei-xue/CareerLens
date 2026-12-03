export default function PreparationSteps({ current, compact = false }: { current: 1 | 2 | 3; compact?: boolean }) {
  const labels = ["设置产出与时间", "确认任务方案", "开始执行"];
  return <p className={`m-0 text-12 text-ink-muted ${compact ? "" : "mb-5"}`} aria-label={`准备流程：第 ${current} 步，共 3 步`}>
    <span className="tabular-nums text-ink-secondary">{current} / 3</span>
    <span aria-hidden="true" className="px-2 text-line-strong">·</span>
    <span className="text-ink">{labels[current - 1]}</span>
  </p>;
}
