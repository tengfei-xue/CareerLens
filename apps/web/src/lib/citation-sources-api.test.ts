import assert from "node:assert/strict";
import test from "node:test";
import { fetchCitationSources, parseCitationSources } from "./research-api.ts";

const originalFetch = globalThis.fetch;

const group = {
  file: "src/app.py",
  source_id: "source-1",
  source_version_id: "version-1",
  locator_json: { source: { path: "src/app.py" } },
  citation_count: 3,
  tasks: [{ task_id: "task-1", goal: "研究目标" }],
};
const summary = { items: [group], reports_scanned: 2, reports_unreadable: 1, truncated: true };

test("requests the workspace citation summary scoped to the selected role", async () => {
  const urls: string[] = [];
  globalThis.fetch = async (input, init) => {
    urls.push(new Request(input, init).url);
    return Response.json(summary);
  };
  try {
    assert.deepEqual(await fetchCitationSources("role 1"), summary);
    await fetchCitationSources("");
    assert.deepEqual(urls, [
      "http://127.0.0.1:8000/v1/research-results/citation-sources?role_id=role%201",
      "http://127.0.0.1:8000/v1/research-results/citation-sources",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects malformed citation summaries", () => {
  for (const value of [
    null,
    { ...summary, truncated: "no" },
    { ...summary, reports_scanned: -1 },
    { ...summary, items: [{ ...group, file: "" }] },
    { ...summary, items: [{ ...group, citation_count: 0 }] },
    { ...summary, items: [{ ...group, locator_json: [] }] },
    { ...summary, items: [{ ...group, tasks: [{ task_id: "task-1" }] }] },
  ]) {
    assert.throws(() => parseCitationSources(value), /Invalid response/);
  }
});
