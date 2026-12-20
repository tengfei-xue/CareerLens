"use client";

import { createContext, useContext } from "react";

export type SourcesWorkspaceValue = {
  /** 当前选中的目标岗位；空串表示「全部岗位」。 */
  roleId: string;
  setRoleId: (roleId: string) => void;
  /** 每次自增都会让「我的收藏」重新读取。 */
  savedRefresh: number;
  refreshSaved: () => void;
  setDiscoverCount: (count: number) => void;
  setSavedCount: (count: number) => void;
  showToast: (message: string, undo?: (() => void) | null) => void;
};

export const SourcesWorkspaceContext = createContext<SourcesWorkspaceValue>({
  roleId: "",
  setRoleId: () => {},
  savedRefresh: 0,
  refreshSaved: () => {},
  setDiscoverCount: () => {},
  setSavedCount: () => {},
  showToast: () => {},
});

export function useSourcesWorkspace(): SourcesWorkspaceValue {
  return useContext(SourcesWorkspaceContext);
}
