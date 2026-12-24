/* 账户资料（昵称、头像）在设置页改完后，外壳里的账户显示要跟着重新读一次。
   用一个全局事件通知，不把设置页的状态塞进外壳的 context。 */
export const ACCOUNT_CHANGED_EVENT = "careerlens:account-changed";

export function notifyAccountChanged(): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new Event(ACCOUNT_CHANGED_EVENT));
}

export function subscribeAccountChanged(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(ACCOUNT_CHANGED_EVENT, listener);
  return () => window.removeEventListener(ACCOUNT_CHANGED_EVENT, listener);
}
