// 登录完成后浏览器可能尚未提交会话 cookie，首个客户端请求会与之竞争。
// 遇到 401 时仅重试一次，让新账户直接进入工作区，而不是弹出固定的报错。
export async function retryAfterSessionRace<T>(
  load: () => Promise<T>,
  delayMs = 500,
): Promise<T> {
  try {
    return await load();
  } catch (cause) {
    if (
      typeof cause !== "object" ||
      cause === null ||
      !("status" in cause) ||
      (cause as { status?: unknown }).status !== 401
    ) {
      throw cause;
    }
    await new Promise((resolve) => setTimeout(resolve, delayMs));
    return load();
  }
}
