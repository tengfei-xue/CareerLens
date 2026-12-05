import Link from "next/link";
import { normalizeTaskId } from "../../lib/task-session";
import { segmentedGroupClass, segmentedItemClass } from "../ui/segmented";

export type LearningSearchParams = { roleId?: string | string[]; draftId?: string | string[] };

export function learningSelection({ roleId, draftId }: LearningSearchParams) {
  return {
    roleId: typeof roleId === "string" ? normalizeTaskId(roleId) ?? "" : "",
    draftId: typeof draftId === "string" ? normalizeTaskId(draftId) ?? "" : "",
  };
}

export function learningResourcesHref(path: "/sources" | "/sources/saved", roleId = "", draftId = "") {
  const params = new URLSearchParams();
  if (roleId) params.set("roleId", roleId);
  if (draftId) params.set("draftId", draftId);
  return params.size ? path + "?" + params : path;
}

export default function LibraryTabs({ saved = false, roleId, draftId }: {
  saved?: boolean; roleId?: string; draftId?: string;
}) {
  return <nav className={segmentedGroupClass} role="tablist" aria-label="学习资料">
    <Link className={segmentedItemClass(!saved)} href={learningResourcesHref("/sources", roleId, draftId)} role="tab" aria-selected={!saved} aria-current={!saved ? "page" : undefined}>系统查找</Link>
    <Link className={segmentedItemClass(saved)} href={learningResourcesHref("/sources/saved", roleId, draftId)} role="tab" aria-selected={saved} aria-current={saved ? "page" : undefined}>我的收藏</Link>
  </nav>;
}
