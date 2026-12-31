const RECOVERY_FORM_SELECTOR =
  '[aria-label="恢复已有任务"][data-hydrated="true"] #recovery-task-id';

export function hydrationProbeExpression() {
  return `!!document.querySelector(${JSON.stringify(RECOVERY_FORM_SELECTOR)})`;
}
