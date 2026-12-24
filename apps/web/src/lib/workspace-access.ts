import { fetchOperationsAccess, type OperationsAccess } from "./operations-api.ts";

// 登录状态是每个页面都要读的东西：侧栏的登录闸门和账户菜单各发一次请求，
// 后端慢的时候用户看到的是一整页空白。所以同一时刻只问后端一次，
// 并且上次确认的结果先让页面画出来，过期后在后台重新确认。
const FRESH_MS = 15000;
const SESSION_KEY = "careerlens:workspace-access";

type Entry = { value: OperationsAccess; at: number };
/* 开发模式下登录闸门和账户菜单可能被打进不同的脚本分片，各持一份模块状态；
   挂在全局对象上才能保证整个标签页只问后端一次。 */
type Shared = { inflight: Promise<OperationsAccess> | null; settled: Entry | null };
const shared: Shared = ((globalThis as { __careerlensAccess?: Shared }).__careerlensAccess ??= { inflight: null, settled: null });

function isAccess(value: unknown): value is OperationsAccess {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<OperationsAccess>;
  return typeof candidate.allowed === "boolean" && candidate.scope === "current_workspace"
    && (candidate.identity_mode === "controlled_local"
      || candidate.identity_mode === "local"
      || candidate.identity_mode === "oidc");
}

function readSession(): Entry | null {
  try {
    const raw = window.sessionStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const entry = JSON.parse(raw) as { value?: unknown; at?: unknown };
    if (!isAccess(entry.value) || typeof entry.at !== "number" || !Number.isFinite(entry.at)) return null;
    return { value: entry.value, at: entry.at };
  } catch { return null; }
}

function writeSession(entry: Entry): void {
  try { window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(entry)); } catch { /* 隐私模式下不可写 */ }
}

/* 同步读出上次确认的结果：页面用它决定第一帧画什么，不必等后端。 */
export function readWorkspaceAccess(): OperationsAccess | null {
  if (shared.settled) return shared.settled.value;
  if (typeof window === "undefined") return null;
  const remembered = readSession();
  if (!remembered) return null;
  shared.settled = remembered;
  return remembered.value;
}

/* 向后端确认一次登录状态。同一时刻只发一个请求；
   刚确认过的结果在很短时间内直接复用，过期后必须重新问。
   页面先用 readWorkspaceAccess 画第一帧，再用它把状态校准回来。 */
export function confirmWorkspaceAccess(
  request: () => Promise<OperationsAccess> = () => fetchOperationsAccess(),
): Promise<OperationsAccess> {
  const now = Date.now();
  if (shared.settled && now - shared.settled.at < FRESH_MS) return Promise.resolve(shared.settled.value);
  if (!shared.inflight) {
    const pending = request();
    shared.inflight = pending;
    const clear = () => { if (shared.inflight === pending) shared.inflight = null; };
    pending.then((value) => {
      const entry: Entry = { value, at: Date.now() };
      shared.settled = entry;
      writeSession(entry);
      clear();
    }, () => {
      // 确认失败必须作废旧结果：否则登出后刷新，页面还停在已登录的样子。
      shared.settled = null;
      try { window.sessionStorage.removeItem(SESSION_KEY); } catch { /* 没有可清的 */ }
      clear();
    });
  }
  return shared.inflight;
}

export function resetWorkspaceAccess(): void {
  shared.inflight = null;
  shared.settled = null;
  try { window.sessionStorage.removeItem(SESSION_KEY); } catch { /* 没有可清的 */ }
}
