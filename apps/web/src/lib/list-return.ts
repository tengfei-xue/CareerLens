/* 列表页把自己的筛选条件写在地址栏里。用户从筛选后的列表点进详情，
   看完后点侧栏回到列表，侧栏链接是静态的，筛选条件就全丢了，
   看到的是一份和离开前完全不同的列表。
   这里算出侧栏链接该不该带上记住的查询串。 */

/* 只有列表页自己的查询串才算数：详情页上的 ?history=… 是"从哪个列表来"的标记，
   记下来会让侧栏带上一个用户没选过的筛选。 */
const LIST_PATHS = new Set(["/research/history", "/results", "/roles"]);

export function listQueryKey(pathname: string): string {
  return `careerlens:list-query:${pathname}`;
}

/* href 可能是 "/roles?view=saved&q=…"，判断前先取路径部分。 */
function pathOf(href: string): string {
  const at = href.indexOf("?");
  return at === -1 ? href : href.slice(0, at);
}

export function isListPath(pathname: string): boolean {
  return LIST_PATHS.has(pathOf(pathname));
}

/* 列表页自己改了地址栏（replaceState）时调用：把当前查询串同步给返回入口。
   页面上的「清除筛选」也是走 replaceState，外壳读不到这次变化，
   不在这里清掉的话，之后从详情点侧栏回来，旧筛选会自己复活。 */
export function rememberListQuery(
  href: string,
  storage: Pick<Storage, "setItem" | "removeItem"> | null = typeof window === "undefined" ? null : safeSessionStorage(),
): void {
  if (!storage || !isListPath(href)) return;
  const at = href.indexOf("?");
  try {
    if (at === -1) storage.removeItem(listQueryKey(pathOf(href)));
    else storage.setItem(listQueryKey(pathOf(href)), href.slice(at));
    // 记下"这一页由页面自己同步"，外壳看到后不再按它读到的地址栏去清。
    storage.setItem(ownedKey(pathOf(href)), "1");
  } catch { /* 存储不可用时返回入口退回到默认列表 */ }
}

function safeSessionStorage(): Storage | null {
  try { return window.sessionStorage; } catch { return null; }
}

/* 页面自己同步过之后打的标记；外壳据此让位。 */
function ownedKey(pathname: string): string {
  return `${listQueryKey(pathname)}:owned`;
}

export function isListQueryOwned(
  pathname: string,
  storage: Pick<Storage, "getItem"> | null = typeof window === "undefined" ? null : safeSessionStorage(),
): boolean {
  if (!storage) return false;
  try { return storage.getItem(ownedKey(pathOf(pathname))) !== null; } catch { return false; }
}

/* 外壳观察到地址栏变化时调用：该不该把这一页记着的查询串作废。
   页面自己同步过的列表页（owned）不让外壳清：外壳读到的可能还是旧地址栏，
   一清就把页面刚记下的筛选抹掉。
   其余情况，地址栏里没有筛选就说明用户到了另一份列表，旧筛选必须作废。 */
export function shouldForgetListQuery(
  pathname: string,
  search: string,
  parentHref: string | null,
  owned: boolean,
): boolean {
  return !search && pathname !== parentHref && !owned;
}

/* 侧栏链接的目标地址。记着筛选就拼回去，否则原样返回。 */
export function navHrefWithListQuery(
  href: string,
  remembered: string | null | undefined,
): string {
  if (!remembered || !isListPath(href)) return href;
  return href + (remembered.startsWith("?") ? remembered : `?${remembered}`);
}
