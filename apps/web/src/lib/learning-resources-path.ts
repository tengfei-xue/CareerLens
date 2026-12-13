import { normalizeTaskId } from "./task-session";

export type LearningSearchParams = { roleId?: string | string[]; draftId?: string | string[]; gap?: string | string[]; add?: string | string[] };

export function learningSelection({ roleId, draftId, gap }: LearningSearchParams) {
  return {
    roleId: typeof roleId === "string" ? normalizeTaskId(roleId) ?? "" : "",
    draftId: typeof draftId === "string" ? normalizeTaskId(draftId) ?? "" : "",
    gap: typeof gap === "string" ? gap.trim().slice(0, 160) : "",
  };
}

export function learningResourcesHref(path: "/sources" | "/sources/saved", roleId?: string, draftId?: string): string {
  const params = new URLSearchParams();
  if (roleId) params.set("roleId", roleId);
  if (draftId) params.set("draftId", draftId);
  const query = params.toString();
  return query ? `${path}?${query}` : path;
}
