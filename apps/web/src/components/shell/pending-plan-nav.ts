"use client";

import { createContext, useContext, useEffect, type Dispatch, type SetStateAction } from "react";

export const PendingPlanNav = createContext<Dispatch<SetStateAction<string | null>> | null>(null);

export function usePendingPlanNav(taskId: string | undefined, pending: boolean) {
  const setPendingPath = useContext(PendingPlanNav);
  useEffect(() => {
    if (!setPendingPath || !taskId || !pending) return;
    const path = `/research/${encodeURIComponent(taskId)}/plan`;
    setPendingPath(path);
    return () => setPendingPath((current) => current === path ? null : current);
  }, [taskId, pending, setPendingPath]);
}
