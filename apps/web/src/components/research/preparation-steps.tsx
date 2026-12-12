// 编号步骤条在真实流程里没有导航作用，还让页面看起来像向导模板。
// 当前进度由页面标题和主按钮表达，因此这里不再渲染任何内容。
export default function PreparationSteps(_: { current: 1 | 2 | 3; compact?: boolean }) {
  return null;
}
