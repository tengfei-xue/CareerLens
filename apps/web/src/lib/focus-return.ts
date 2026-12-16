/* 浮层关闭后，键盘焦点必须回到打开它的那个控件。
   触发浮层的按钮有时在浮层打开的瞬间被隐藏或卸载（例如点完「导出」后菜单收起），
   这时浏览器无法把焦点还给一个已经不显示的元素，只能丢回页面顶部，
   键盘用户得从头再 Tab 一遍。这里记录"谁打开的"，关闭时自己还回去。 */

export type FocusReturnTarget = { focus: () => void; isConnected: boolean };
export type FocusStore = { current: FocusReturnTarget | null };

/* 浮层打开时调用：记下触发它的控件。 */
export function rememberFocusOpener(store: FocusStore, active: unknown): void {
  const element = active as FocusReturnTarget | null;
  store.current = element && typeof element.focus === "function" ? element : null;
}

/* 浮层关闭时调用：算出焦点该还给谁。
   opener 是打开浮层的控件；它跟着浮层一起被隐藏时（例如点完「导出」后菜单收起，
   菜单项本身不再显示），退回到 fallback——它所在折叠菜单的标题。
   两种情况不接管：
     1. 焦点已经落在别处（用户自己在浮层外点了别处），不抢焦点；
     2. 两个候选都不可用。 */
export function chooseFocusReturnTarget(
  store: FocusStore,
  active: unknown,
  body: unknown,
  isUsable: (target: FocusReturnTarget) => boolean,
  fallback: FocusReturnTarget | null = null,
): FocusReturnTarget | null {
  const opener = store.current;
  store.current = null;
  // 焦点还在 body 上（无处可去），才需要接管。
  if (active && active !== body) return null;
  if (opener && isUsable(opener)) return opener;
  return fallback && isUsable(fallback) ? fallback : null;
}
