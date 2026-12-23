import { API_ORIGIN } from "./api-credentials.ts";

/* 后端回 401 LOGIN_REQUIRED 说明会话已经没了：这时页面上的任何入口都只会继续
   报 401，把浏览器交给登录入口比让用户对着一行英文报错猜原因更快。
   登录完会回到首页；如果回来后仍然 401（比如浏览器没带上会话 Cookie），
   再自动跳一次就成了登录页和首页之间的死循环，所以短时间内只自动跳一次，
   之后交给页面上的登录入口让人自己点。 */
const RECENT_KEY = "careerlens:login-redirect-at";
const RECENT_MS = 30000;
/* 存储不可用（隐私模式等）时退回进程内标记，保证同一页面只跳一次。 */
let redirecting = false;

function redirectedRecently(): boolean {
  try {
    const at = Number(window.sessionStorage.getItem(RECENT_KEY));
    return Number.isFinite(at) && Date.now() - at < RECENT_MS;
  } catch {
    return false;
  }
}

export function redirectToLogin(): void {
  if (typeof window === "undefined" || redirectedRecently()) return;
  try { window.sessionStorage.setItem(RECENT_KEY, String(Date.now())); }
  catch { if (redirecting) return; redirecting = true; }
  window.location.replace(API_ORIGIN + "/auth/login");
}
