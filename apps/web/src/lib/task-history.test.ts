import assert from "node:assert/strict";
import test from "node:test";

import {
  parseTaskCatalogFilters, taskCatalogHref, taskHrefWithCatalog, taskHistoryHref,
  type TaskCatalogFilters,
} from "./task-history.ts";

const TASK_ID = "5b0c1f10-0001-4d01-8a01-000000000001";
const ROLE_ID = "8b0c1f10-0001-4d01-8a01-000000000002";

function filters(overrides: Partial<TaskCatalogFilters> = {}): TaskCatalogFilters {
  return {
    query: "",
    status: "",
    roleId: "",
    taskKind: "",
    deliverable: "",
    dateFrom: "",
    dateTo: "",
    ...overrides,
  };
}

test("catalog filters read only known, valid query values", () => {
  const value = parseTaskCatalogFilters(new URLSearchParams({
    query: `  ${"SQL ".repeat(60)}  `,
    status: "partial",
    role_id: ROLE_ID.toUpperCase(),
    task_kind: "interview_preparation",
    deliverable: "gap_report",
    date_from: "2026-11-01",
    date_to: "2026-11-30",
    account_id: "private-account",
    return_to: "https://example.test/phish",
  }), true);

  assert.equal(value.query, "SQL ".repeat(60).trim().slice(0, 200));
  assert.equal(value.status, "partial");
  assert.equal(value.roleId, ROLE_ID);
  assert.equal(value.taskKind, "interview_preparation");
  assert.equal(value.deliverable, "gap_report");
  assert.equal(value.dateFrom, "2026-11-01");
  assert.equal(value.dateTo, "2026-11-30");
  assert.equal(Object.keys(value).sort().join(","), "dateFrom,dateTo,deliverable,query,roleId,status,taskKind");
});

test("catalog filters reject invalid enums, ids, dates and reversed ranges", () => {
  const value = parseTaskCatalogFilters(new URLSearchParams({
    status: "complete",
    role_id: "../../settings",
    task_kind: "unknown",
    deliverable: "legacy_report",
    date_from: "2026-11-31",
    date_to: "not-a-date",
  }), false);
  assert.deepEqual(value, filters());

  const reversed = parseTaskCatalogFilters(new URLSearchParams({
    date_from: "2026-12-01",
    date_to: "2026-11-01",
  }), false);
  assert.equal(reversed.dateFrom, "");
  assert.equal(reversed.dateTo, "");
});

test("deliverable is preserved only for the results catalog", () => {
  const value = filters({ deliverable: "interview_checklist" });
  assert.match(taskCatalogHref(true, value), /deliverable=interview_checklist/);
  assert.doesNotMatch(taskCatalogHref(false, value), /deliverable/);
  assert.doesNotMatch(
    taskHrefWithCatalog(`/research/${TASK_ID}`, value),
    /deliverable|interview_checklist/,
  );
});

test("results status accepts only the values rendered by the results filter", () => {
  assert.equal(parseTaskCatalogFilters(new URLSearchParams({ status: "running" }), true).status, "");
  assert.equal(parseTaskCatalogFilters(new URLSearchParams({ status: "partial" }), true).status, "partial");
  assert.equal(parseTaskCatalogFilters(new URLSearchParams({ status: "running" })).status, "running");
});

test("catalog URLs are canonical and restore direct-link filters on refresh", () => {
  const value = filters({
    query: "SQL & API",
    status: "running",
    roleId: ROLE_ID,
    taskKind: "interview_preparation",
    dateFrom: "2026-11-01",
    dateTo: "2026-11-30",
  });
  const href = taskCatalogHref(false, value);
  assert.equal(
    href,
    `/research/history?query=SQL+%26+API&status=running&role_id=${ROLE_ID}` +
      "&task_kind=interview_preparation&date_from=2026-11-01&date_to=2026-11-30",
  );
  assert.deepEqual(parseTaskCatalogFilters(new URL(href, "https://cr.local").searchParams), value);
  assert.deepEqual(
    parseTaskCatalogFilters(new URL(taskHistoryHref(value), "https://cr.local").searchParams),
    value,
  );
});

test("task links keep only filter context, preserve fragments and reject unsafe targets", () => {
  const value = filters({
    query: "backend",
    status: "partial",
    roleId: ROLE_ID,
    taskKind: "interview_preparation",
    dateFrom: "2026-11-01",
    dateTo: "2026-11-30",
  });
  const href = taskHrefWithCatalog(`/research/${TASK_ID}/report#claim-2`, value);
  const target = new URL(href, "https://cr.local");
  assert.equal(target.pathname, `/research/${TASK_ID}/report`);
  assert.equal(target.hash, "#claim-2");
  assert.deepEqual(parseTaskCatalogFilters(new URLSearchParams(target.searchParams.get("history") ?? "")), value);
  assert.doesNotMatch(href, /private-account|example\.test/);

  assert.equal(
    taskHrefWithCatalog(`/research/${TASK_ID}`, filters({ roleId: ROLE_ID })),
    `/research/${TASK_ID}?history=role_id%3D${ROLE_ID}`,
  );
  assert.equal(
    taskHrefWithCatalog(`/research/${TASK_ID}/report?return_to=https%3A%2F%2Fevil.test`, value),
    `/research/${TASK_ID}/report?return_to=https%3A%2F%2Fevil.test`,
  );
  assert.equal(taskHrefWithCatalog("https://evil.test/report", value), "https://evil.test/report");
  assert.equal(taskHrefWithCatalog("javascript:alert(1)", value), "javascript:alert(1)");
});

test("links from My Results preserve validated result filters and their origin", () => {
  const value = filters({ query: "SQL & API", status: "partial", deliverable: "gap_report", roleId: ROLE_ID });
  const path = "/research/" + TASK_ID + "/report";
  const target = new URL(taskHrefWithCatalog(path + "#claim-2", value, true), "http://cr.local");
  assert.equal(target.hash, "#claim-2");
  assert.equal(target.pathname, path);
  assert.equal(target.searchParams.has("history"), false);
  assert.deepEqual(parseTaskCatalogFilters(new URLSearchParams(target.searchParams.get("results") ?? ""), true), value);
  assert.equal(taskHrefWithCatalog(path, filters(), true), path);
  assert.equal(taskHrefWithCatalog("https://example.test/report", value, true), "https://example.test/report");
});
