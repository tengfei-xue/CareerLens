"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, type ComponentProps } from "react";

import { parseTaskCatalogFilters, taskHrefWithHistory, taskHistoryHref } from "../../lib/task-history";

export function useTaskHistoryNavigation() {
  const params = useSearchParams();
  const filters = parseTaskCatalogFilters(new URLSearchParams(params?.get("history") ?? ""));
  const historyHref = taskHistoryHref(filters);
  const taskHref = useCallback((href: string) => taskHrefWithHistory(href, filters), [
    filters.query, filters.status, filters.roleId, filters.taskKind,
    filters.deliverable, filters.dateFrom, filters.dateTo,
  ]);
  return { historyHref, taskHref };
}

export default function TaskHistoryLink({ href, ...props }: Omit<ComponentProps<typeof Link>, "href"> & { href: string }) {
  const { historyHref, taskHref } = useTaskHistoryNavigation();
  return <Link {...props} href={href === "/research/history" ? historyHref : taskHref(href)} />;
}
