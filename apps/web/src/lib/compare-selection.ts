import { MAX_COMPARE_ROLES, MIN_COMPARE_ROLES } from "./compare-limits.ts";

const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/* 对比页把选中的岗位写进地址栏：用户点「补充背景」去改个人背景再回来，
   原来对比的是哪几个岗位必须还在，而不是回到一份重新默认选中的对比。
   这里只做解析和拼串，页面自己负责和实际岗位列表求交集。 */
export function readCompareSelection(search: string): string[] {
  const raw = new URLSearchParams(search).get("roles");
  if (!raw) return [];
  const seen = new Set<string>();
  const ids: string[] = [];
  for (const part of raw.split(",")) {
    const id = part.trim().toLowerCase();
    if (!ID.test(id) || seen.has(id)) continue;
    seen.add(id);
    ids.push(id);
    if (ids.length >= MAX_COMPARE_ROLES) break;
  }
  return ids;
}

export function compareSelectionSearch(ids: string[]): string {
  const kept = ids.slice(0, MAX_COMPARE_ROLES);
  return kept.length ? "?" + new URLSearchParams({ roles: kept.join(",") }).toString() : "";
}

export { MAX_COMPARE_ROLES, MIN_COMPARE_ROLES };
