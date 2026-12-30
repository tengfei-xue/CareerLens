// 登录始终启用：浏览器始终携带会话凭据，后端地址可按需覆盖。
const configured = process.env.next_public_api_origin?.trim();

function isLoopback(hostname: string): boolean {
  return hostname === "localhost" || hostname === "127.0.0.1" || hostname === "[::1]" || hostname === "::1";
}

function apiOrigin(): string {
  const origin = configured || "http://127.0.0.1:8000";
  const url = new URL(origin);
  const insecureLoopback = url.protocol === "http:" && isLoopback(url.hostname);
  if (
    (url.protocol !== "https:" && !insecureLoopback) ||
    url.username || url.password || url.href !== url.origin + "/"
  ) {
    throw new Error("next_public_api_origin must use HTTPS or a loopback HTTP address");
  }
  return url.origin;
}

export const API_ORIGIN = apiOrigin();
export const API_CREDENTIALS: RequestCredentials = "include";
