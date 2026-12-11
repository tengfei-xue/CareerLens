export function learningResourcesHref(path: "/sources" | "/sources/saved", roleId = "", draftId = "") {
  const params = new URLSearchParams();
  if (roleId) params.set("roleId", roleId);
  if (draftId) params.set("draftId", draftId);
  return params.size ? path + "?" + params : path;
}
