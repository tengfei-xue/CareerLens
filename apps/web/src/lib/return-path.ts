/* 「返回」入口的目标地址来自地址栏参数，只能接受本站的相对路径：
   "//evil.example" 会被浏览器当成站外地址，"\/x" 在部分浏览器里同样会跳出本站。 */
export function safeReturnPath(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const path = value.trim();
  if (!path.startsWith("/") || path.startsWith("//")) return null;
  if (path.includes("\\") || /[\u0000-\u001f]/.test(path)) return null;
  return path;
}
