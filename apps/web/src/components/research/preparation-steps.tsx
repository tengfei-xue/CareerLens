import Icon from "../ui/icon";

export default function PreparationSteps({ current }: { current: 1 | 2 | 3 }) {
  return <ol className="preparation-steps" aria-label="准备流程">
    {["设置产出与时间", "确认任务方案", "开始执行"].map((label, i) => <li key={label}
      className={i + 1 < current ? "is-done" : i + 1 === current ? "is-current" : undefined}
      aria-current={i + 1 === current ? "step" : undefined}>
      <span className="preparation-step-mark">{i + 1 < current ? <Icon name="check" size={15} /> : i + 1}</span>
      <span>{label}</span>
    </li>)}
  </ol>;
}
