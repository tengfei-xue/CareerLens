"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, type ComponentProps } from "react";

import { parseTaskCatalogFilters, taskCatalogHref, taskHrefWithCatalog, taskHistoryHref } from "../../lib/task-history";

export function useTaskHistoryNavigation() {
  const params = useSearchParams();
  const filters = parseTaskCatalogFilters(new URLSearchParams(params?.get("history") ?? ""));
  const historyHref = taskHistoryHref(filters);
  const fromResults = params?.has("results") === true;
  const returnFilters = fromResults
    ? parseTaskCatalogFilters(new URLSearchParams(params?.get("results") ?? ""), true)
    : filters;
  const resultsHref = fromResults ? taskCatalogHref(true, returnFilters) : null;
  const taskHref = useCallback((href: string) => taskHrefWithCatalog(href, returnFilters, fromResults), [
    fromResults, returnFilters.query, returnFilters.status, returnFilters.roleId, returnFilters.taskKind,
    returnFilters.deliverable, returnFilters.dateFrom, returnFilters.dateTo,
  ]);
  return { historyHref, resultsHref, taskHref };
}

export default function TaskHistoryLink({ href, ...props }: Omit<ComponentProps<typeof Link>, "href"> & { href: string }) {
  const { historyHref, taskHref } = useTaskHistoryNavigation();
  return <Link {...props} href={href === "/research/history" ? historyHref : taskHref(href)} />;
}
