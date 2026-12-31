import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReportView, { publicationMetaRows } from "./report-view.ts";
import { fetchResearchReport } from "./research-api.ts";

const TASK_ID = "5b0c1f10-0001-4d01-8a01-000000000001";
const OPERATION_ID = "5b0c1f10-0008-4d01-8a01-000000000008";
const COMMIT = "0123456789abcdef0123456789abcdef01234567";
const RESULT_SHA = "a".repeat(64);
const READBACK_SHA = "b".repeat(64);
const CHUNK_ID = "5b0c1f10-0005-4d01-8a01-000000000005";

function publicationReport() {
  return {
    id: "5b0c1f10-0007-4d01-8a01-000000000007",
    task_id: TASK_ID,
    run_id: "5b0c1f10-0002-4d01-8a01-000000000002",
    operation_id: OPERATION_ID,
    result_sha256: RESULT_SHA,
    readback_sha256: READBACK_SHA,
    body_json: {
      schema_version: "research-report-v1",
      adapter: "deterministic-copy-v1",
      goal: "LangGraph",
      claims: [{
        id: "5b0c1f10-0006-4d01-8a01-000000000006",
        type: "fact",
        review_status: "verified",
        text: "Evidence-backed result",
        citation_ids: [CHUNK_ID],
      }],
      unknowns: [],
    },
    citations: [{
      claim_id: "5b0c1f10-0006-4d01-8a01-000000000006",
      ordinal: 0,
      source_id: "5b0c1f10-0003-4d01-8a01-000000000003",
      source_version_id: "5b0c1f10-0004-4d01-8a01-000000000004",
      chunk_id: CHUNK_ID,
      quote: "A quote from the published evidence.",
      locator_json: {
        source: {
          repository_uri: "https://github.com/example/repo",
          path: "README.md",
          commit_sha: COMMIT,
        },
        line_start: 3,
        line_end: 4,
        char_start: 10,
        char_end: 43,
        byte_start: 10,
        byte_end: 43,
        snapshot_sha256: "c".repeat(64),
      },
    }],
  };
}

async function withReportResponse(payload: unknown, run: () => Promise<void>) {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => Response.json(payload);
  try {
    await run();
  } finally {
    globalThis.fetch = originalFetch;
  }
}

test("parses production publication provenance and renders report citations and locators", async () => {
  await withReportResponse(publicationReport(), async () => {
    const report = await fetchResearchReport(TASK_ID);
    assert.deepEqual(report.publication, {
      operation_id: OPERATION_ID,
      result_sha256: RESULT_SHA,
      readback_sha256: READBACK_SHA,
    });

    const markup = renderToStaticMarkup(createElement(ReportView, { report }));
    // Publication provenance is audit data: it is projected for the report page's
    // technical appendix, not rendered as a second collapsed block in the body.
    assert.deepEqual(publicationMetaRows(report), [
      ["发布操作", OPERATION_ID],
      ["结果摘要", RESULT_SHA],
      ["回读摘要", READBACK_SHA],
    ]);
    assert.doesNotMatch(markup, /报告校验信息|发布操作|结果摘要|回读摘要/);
    assert.ok(markup.includes("A quote from the published evidence."));
    assert.ok(markup.includes("README.md"));
    assert.ok(markup.includes(COMMIT));
    assert.ok(markup.includes("字符区间 [10, 43)"));
    assert.ok(markup.includes("字节区间 [10, 43)"));
    assert.ok(markup.includes("快照"));
    assert.ok(markup.includes(`https://github.com/example/repo/blob/${COMMIT}/README.md#L3-L4`));
    assert.match(markup, /复制证据摘要/);
  });
});

test("rejects incomplete publication provenance", async () => {
  const payload = publicationReport();
  delete (payload as { result_sha256?: string }).result_sha256;
  await withReportResponse(payload, async () => {
    await assert.rejects(fetchResearchReport(TASK_ID), /Invalid response/);
  });
});
