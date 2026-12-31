/**
 * Web API client contract test for the real-API success payload.
 *
 * Provenance: the fixture shapes below are a de-identified, minimal copy of the
 * JSON the real FastAPI routes returned in
 * `tests/test_api_report_success_offline.py` (a succeeded task status plus
 * `GET /v1/research-tasks/{id}/report` over a real public snapshot workflow run).
 * Every identifier, digest, quote and offset here is SYNTHETIC; this file holds
 * no real personal data, credential, workspace or actor identifier.
 *
 * Scope: this drives the existing `research-api.ts` parsing boundary and the
 * exported `ReportView` component with a stubbed `fetch` and static rendering.
 * It is NOT a browser test, NOT a real-HTTP test and NOT a Web-to-backend
 * end-to-end test; it does not replace the browser/real-HTTP joint verification
 * of the same contract.
 */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReportView, { exportReportMarkdown } from "./report-view.ts";
import { ApiError, fetchResearchReport, fetchResearchStatus, REPORT_SCHEMA_VERSION, type ResearchReport } from "./research-api.ts";

const originalFetch = globalThis.fetch;

// Public snapshot subject of the real acceptance run; not personal data.
const GOAL = "LangGraph";
const TASK_ID = "5b0c1f10-0001-4d01-8a01-000000000001";
const RUN_ID = "5b0c1f10-0002-4d01-8a01-000000000002";
const SOURCE_ID = "5b0c1f10-0003-4d01-8a01-000000000003";
const SOURCE_VERSION_ID = "5b0c1f10-0004-4d01-8a01-000000000004";
const CHUNK_ID = "5b0c1f10-0005-4d01-8a01-000000000005";
const CLAIM_ID = "5b0c1f10-0006-4d01-8a01-000000000006";
const REPORT_ID = "5b0c1f10-0007-4d01-8a01-000000000007";
const COMMIT_SHA = "0123456789abcdef0123456789abcdef01234567";
const QUOTE = "Synthetic quote copied from a verified snapshot chunk.";
// Digests and offsets are derived from the synthetic text so the fixture keeps
// the backend's own invariants (chunk_sha256 == sha256(quote), and the char/byte
// slices address the quote inside the snapshot) instead of inventing values the
// real route could never return.
const SNAPSHOT_TEXT = `# Synthetic README\n\n${QUOTE}\n`;
const QUOTE_START = SNAPSHOT_TEXT.indexOf(QUOTE);
const SNAPSHOT_SHA256 = createHash("sha256").update(SNAPSHOT_TEXT).digest("hex");
const CHUNK_SHA256 = createHash("sha256").update(QUOTE).digest("hex");

type Json = { [key: string]: any };

function succeededStatus(): Json {
  return {
    id: TASK_ID,
    goal: GOAL,
    status: "succeeded",
    current_run_id: RUN_ID,
    version: 7,
    cancel_requested: false,
    pause_requested: false,
    generation: 1,
    run_status: "succeeded",
    error_code: null,
    delivery_recovery: null,
  };
}

function succeededReport(): Json {
  return {
    id: REPORT_ID,
    task_id: TASK_ID,
    run_id: RUN_ID,
    revision: 1,
    schema_version: "research-report-v1",
    created_at: "2026-01-01T00:00:00Z",
    body_json: {
      schema_version: "research-report-v1",
      adapter: "deterministic-copy-v1",
      goal: GOAL,
      claims: [{
        id: CLAIM_ID,
        type: "fact",
        review_status: "verified",
        text: QUOTE,
        citation_ids: [CHUNK_ID],
      }],
      unknowns: [],
    },
    citations: [{
      claim_id: CLAIM_ID,
      ordinal: 0,
      source_id: SOURCE_ID,
      source_version_id: SOURCE_VERSION_ID,
      chunk_id: CHUNK_ID,
      quote: QUOTE,
      locator_json: {
        source: { repository_uri: "https://github.com/example/synthetic-repo", path: "README.md", commit_sha: COMMIT_SHA },
        snapshot_sha256: SNAPSHOT_SHA256,
        chunk_sha256: CHUNK_SHA256,
        parser_version: "lossless-utf8-v1",
        chunker_version: "line-window-v1",
        line_start: 3,
        line_end: 3,
        char_start: QUOTE_START,
        char_end: QUOTE_START + QUOTE.length,
        byte_start: Buffer.byteLength(SNAPSHOT_TEXT.slice(0, QUOTE_START)),
        byte_end: Buffer.byteLength(SNAPSHOT_TEXT.slice(0, QUOTE_START + QUOTE.length)),
      },
    }],
  };
}

async function withResponse(payload: unknown, run: () => Promise<void>): Promise<void> {
  globalThis.fetch = async () => Response.json(payload);
  try { await run(); } finally { globalThis.fetch = originalFetch; }
}

test("parses the succeeded task status of a real workflow run", async () => {
  await withResponse(succeededStatus(), async () => {
    const status = await fetchResearchStatus(TASK_ID);
    assert.equal(status.status, "succeeded");
    assert.equal(status.run_status, "succeeded");
    assert.equal(status.error_code, null);
    assert.equal(status.id, TASK_ID);
    assert.equal(status.goal, GOAL);
    assert.equal(status.current_run_id, RUN_ID);
    assert.equal(status.version, 7);
    assert.equal(status.generation, 1);
    assert.equal(status.cancel_requested, false);
    assert.equal(status.pause_requested, false);
  });
});

test("parses the real report payload through the strict field checks", async () => {
  await withResponse(succeededReport(), async () => {
    const report = await fetchResearchReport(TASK_ID);
    assert.equal(report.body_json.adapter, "deterministic-copy-v1");
    assert.equal(report.body_json.goal, GOAL);
    assert.deepEqual(report.body_json.unknowns, []);
    assert.equal(report.body_json.claims.length, 1);

    const claim = report.body_json.claims[0]!;
    assert.equal(claim.id, CLAIM_ID);
    assert.equal(claim.type, "fact");
    assert.equal(claim.review_status, "verified");
    assert.deepEqual(claim.citation_ids, [CHUNK_ID]);

    assert.equal(report.citations.length, 1);
    const citation = report.citations[0]!;
    assert.equal(citation.ordinal, 0);
    assert.equal(citation.source_id, SOURCE_ID);
    assert.equal(citation.source_version_id, SOURCE_VERSION_ID);
    assert.equal(citation.chunk_id, CHUNK_ID);
    assert.equal(citation.quote, claim.text);
    assert.equal(citation.locator_json.parser_version, "lossless-utf8-v1");
  });
});

test("keeps citation_ids joined to citations by chunk id, with locator fields usable", async () => {
  await withResponse(succeededReport(), async () => {
    const report = await fetchResearchReport(TASK_ID);
    // Mirrors the page join: a claim keeps only citations whose chunk_id it lists.
    const joined = report.body_json.claims.flatMap((claim) =>
      report.citations.filter((citation) => claim.citation_ids.includes(citation.chunk_id)));
    assert.equal(joined.length, 1);
    const [citation] = joined;
    assert.equal(citation!.chunk_id, CHUNK_ID);
    assert.equal(citation!.source_id, SOURCE_ID);
    assert.equal(citation!.source_version_id, SOURCE_VERSION_ID);

    const locator = citation!.locator_json;
    const source = locator.source as Record<string, unknown>;
    assert.equal(source.repository_uri, "https://github.com/example/synthetic-repo");
    assert.equal(source.path, "README.md");
    assert.equal(source.commit_sha, COMMIT_SHA);
    assert.equal(typeof locator.char_start, "number");
    assert.equal(typeof locator.byte_start, "number");
    // The recorded slices still address the quote inside the snapshot.
    assert.equal(SNAPSHOT_TEXT.slice(locator.char_start as number, locator.char_end as number), citation!.quote);
    assert.equal(
      Buffer.from(SNAPSHOT_TEXT).subarray(locator.byte_start as number, locator.byte_end as number).toString("utf8"),
      citation!.quote);
    assert.equal(locator.snapshot_sha256, SNAPSHOT_SHA256);
    assert.equal(locator.chunk_sha256, CHUNK_SHA256);
    // Backend invariant: the stored chunk digest is the digest of the quote itself.
    assert.equal(createHash("sha256").update(citation!.quote).digest("hex"), locator.chunk_sha256);
  });
});

test("an explicit unknown report is consumable with empty claims and citations", async () => {
  const payload = succeededReport();
  payload.body_json.claims = [];
  payload.body_json.unknowns = ["No verifiable in-workspace evidence was retrieved."];
  payload.citations = [];
  await withResponse(payload, async () => {
    const report = await fetchResearchReport(TASK_ID);
    assert.deepEqual(report.body_json.claims, []);
    assert.deepEqual(report.citations, []);
    assert.equal(report.body_json.unknowns.length, 1);
    assert.match(report.body_json.unknowns[0]!, /No verifiable/);
  });
});

test("rejects malformed or missing report fields instead of coercing them", async () => {
  const mutations: Array<[string, (payload: Json) => void]> = [
    ["missing adapter", (p) => { delete p.body_json.adapter; }],
    ["typo adapter key", (p) => { p.body_json.adaptor = p.body_json.adapter; delete p.body_json.adapter; }],
    ["non-string adapter", (p) => { p.body_json.adapter = 1; }],
    ["missing goal", (p) => { delete p.body_json.goal; }],
    ["claims not an array", (p) => { p.body_json.claims = {}; }],
    ["unknowns not an array", (p) => { p.body_json.unknowns = "none"; }],
    ["non-string unknown entry", (p) => { p.body_json.unknowns = [1]; }],
    ["missing claim id", (p) => { delete p.body_json.claims[0].id; }],
    ["non-string citation id", (p) => { p.body_json.claims[0].citation_ids = [1]; }],
    ["citation ids not an array", (p) => { p.body_json.claims[0].citation_ids = "chunk"; }],
    ["missing citations", (p) => { delete p.citations; }],
    ["missing quote", (p) => { delete p.citations[0].quote; }],
    ["string ordinal", (p) => { p.citations[0].ordinal = "0"; }],
    ["missing source_version_id", (p) => { delete p.citations[0].source_version_id; }],
    ["missing locator_json", (p) => { delete p.citations[0].locator_json; }],
    ["array locator_json", (p) => { p.citations[0].locator_json = []; }],
  ];
  for (const [name, mutate] of mutations) {
    const payload = succeededReport();
    mutate(payload);
    await withResponse(payload, async () => {
      await assert.rejects(fetchResearchReport(TASK_ID), /Invalid response/, name);
    });
  }
  await withResponse([succeededReport()], async () => {
    await assert.rejects(fetchResearchReport(TASK_ID), /Invalid response/, "top-level array");
  });
});

test("rejects malformed task status fields and unknown states", async () => {
  const mutations: Array<[string, (payload: Json) => void]> = [
    ["missing id", (p) => { delete p.id; }],
    ["missing goal", (p) => { delete p.goal; }],
    ["unknown state", (p) => { p.status = "unknown-new-state"; }],
    ["numeric state", (p) => { p.status = 200; }],
    ["unknown run state", (p) => { p.run_status = "unknown-new-state"; }],
    ["missing run state", (p) => { delete p.run_status; }],
    ["string version", (p) => { p.version = "7"; }],
    ["fractional generation", (p) => { p.generation = 1.5; }],
    ["negative version", (p) => { p.version = -1; }],
    ["string control flag", (p) => { p.cancel_requested = "false"; }],
    ["missing pause flag", (p) => { delete p.pause_requested; }],
    ["object error", (p) => { p.error_code = {}; }],
  ];
  for (const [name, mutate] of mutations) {
    const payload = succeededStatus();
    mutate(payload);
    await withResponse(payload, async () => {
      await assert.rejects(fetchResearchStatus(TASK_ID), /Invalid response/, name);
    });
  }
});

test("accepts retry_wait from the persisted task and run state contract", async () => {
  const payload = succeededStatus();
  payload.status = payload.run_status = "retry_wait";
  await withResponse(payload, async () => {
    assert.equal((await fetchResearchStatus(TASK_ID)).run_status, "retry_wait");
  });
});

test("keeps shared-chunk evidence bound to its claim in rendering and export", async () => {
  const payload = succeededReport();
  const secondClaim = "synthetic-second-claim";
  payload.body_json.claims.push({ ...payload.body_json.claims[0], id: secondClaim });
  payload.citations.push({ ...payload.citations[0], claim_id: secondClaim, quote: "Second claim evidence" });
  await withResponse(payload, async () => {
    const report = await fetchResearchReport(TASK_ID);
    assert.equal(report.citations[0]?.claim_id, CLAIM_ID);
    const articles = renderReport(report).split('<article ').slice(1);
    assert.equal(articles.length, 2);
    assert.equal(articles[0]!.includes("Second claim evidence"), false);
    assert.equal(articles[1]!.includes(`<blockquote>${QUOTE}</blockquote>`), false);
    const exported = exportReportMarkdown(report).split("### 摘录").slice(1);
    assert.equal(exported.length, 2);
    assert.equal(exported[0]!.includes("Second claim evidence"), false);
    assert.equal(exported[1]!.includes(`> ${QUOTE}`), false);
  });
  delete payload.citations[0].claim_id;
  await withResponse(payload, async () => {
    await assert.rejects(fetchResearchReport(TASK_ID), /Invalid response/);
  });
});

test("HTTP failures surface only the status, never the response body", async () => {
  for (const status of [403, 404, 409, 422, 500]) {
    globalThis.fetch = async () => Response.json(
      { error: { code: "INTERNAL_ERROR", message: "private detail" } }, { status });
    try {
      for (const call of [() => fetchResearchStatus(TASK_ID), () => fetchResearchReport(TASK_ID)]) {
        await assert.rejects(call(), (error: unknown) => {
          assert.ok(error instanceof ApiError, `expected ApiError for ${status}`);
          assert.equal(error.status, status);
          assert.equal(error.message, `Research API returned ${status}`);
          assert.equal(error.message.includes("private detail"), false);
          assert.equal(error.message.includes("INTERNAL_ERROR"), false);
          return true;
        });
      }
    } finally { globalThis.fetch = originalFetch; }
  }
});


test("accepts only the research-report-v1 body version and surfaces it", async () => {
  await withResponse(succeededReport(), async () => {
    const report = await fetchResearchReport(TASK_ID);
    assert.equal(report.body_json.schema_version, REPORT_SCHEMA_VERSION);
    assert.equal(REPORT_SCHEMA_VERSION, "research-report-v1");
  });
});

test("parses a published v5 preparation report with supplementary experience status", async () => {
  const payload = succeededReport();
  payload.body_json.adapter = "deepseek-strict-preparation-report-v5";
  payload.body_json.preparation = {
    schema_version: "interview-preparation-report-v1",
    method: "model-requirement-actions-v1",
    draft_id: TASK_ID,
    draft_digest: "f".repeat(64),
    sections: [{
      kind: "gap_report",
      items: [{
        requirement_line: 1,
        requirement: "Synthetic durable execution",
        background_status: "not_mentioned",
        related_background: [],
        answer_status: "has_experience",
        actions: ["Use the verified execution detail in the interview answer."],
        citation_ids: [CHUNK_ID],
        material_status: "model_referenced",
      }],
    }],
    limitations: ["Synthetic advice requires user verification."],
  };
  Object.assign(payload, {
    operation_id: REPORT_ID,
    result_sha256: "a".repeat(64),
    readback_sha256: "a".repeat(64),
  });
  await withResponse(payload, async () => {
    const report = await fetchResearchReport(TASK_ID);
    assert.equal(report.body_json.adapter, "deepseek-strict-preparation-report-v5");
    assert.equal(report.body_json.preparation?.sections[0]?.items[0]?.answer_status, "has_experience");
  });
});

test("rejects a missing, unknown or non-string body_json.schema_version", async () => {
  const mutations: Array<[string, (payload: Json) => void]> = [
    ["missing version", (p) => { delete p.body_json.schema_version; }],
    ["unknown version", (p) => { p.body_json.schema_version = "research-report-v2"; }],
    ["empty version", (p) => { p.body_json.schema_version = ""; }],
    ["numeric version", (p) => { p.body_json.schema_version = 1; }],
    ["null version", (p) => { p.body_json.schema_version = null; }],
    ["version only on the report row", (p) => {
      delete p.body_json.schema_version;
      p.schema_version = "research-report-v1";
    }],
  ];
  for (const [name, mutate] of mutations) {
    const payload = succeededReport();
    mutate(payload);
    await withResponse(payload, async () => {
      await assert.rejects(fetchResearchReport(TASK_ID), /Invalid response/, name);
    });
  }
});

function renderReport(report: ResearchReport) {
  return renderToStaticMarkup(createElement(ReportView, { report }));
}

async function parsedReport(): Promise<ResearchReport> {
  let parsed: ResearchReport | undefined;
  await withResponse(succeededReport(), async () => { parsed = await fetchResearchReport(TASK_ID); });
  assert.ok(parsed);
  return parsed!;
}

test("renders each claim with only the citations its citation_ids name by chunk id", async () => {
  const payload = succeededReport();
  // A citation nobody references must stay off the page, and a claim that names
  // a missing chunk must simply render without a quote.
  payload.citations.push({
    claim_id: CLAIM_ID, ordinal: 1, source_id: SOURCE_ID, source_version_id: SOURCE_VERSION_ID,
    chunk_id: "5b0c1f10-0005-4d01-8a01-0000000000ff", quote: "Unreferenced synthetic quote.",
    locator_json: { line_start: 9, line_end: 9 },
  });
  payload.body_json.claims.push({
    id: "5b0c1f10-0006-4d01-8a01-0000000000ee", type: "inference", review_status: "unverified",
    text: "Synthetic inference without a resolvable chunk.", citation_ids: ["5b0c1f10-0005-4d01-8a01-0000000000dd"],
  });
  let report: ResearchReport | undefined;
  await withResponse(payload, async () => { report = await fetchResearchReport(TASK_ID); });
  const html = renderReport(report!);

  assert.equal((html.match(/<article /g) ?? []).length, 2);
  assert.equal((html.match(/<blockquote>/g) ?? []).length, 1);
  assert.ok(html.includes(QUOTE));
  assert.equal(html.includes("Unreferenced synthetic quote."), false);
  assert.match(html, /资料原文/);
  assert.match(html, /原文已核对/);
  assert.match(html, /推断/);
  assert.match(html, /未核验/);
});

test("renders the citation quote, source, version and locator from the real payload shape", async () => {
  const html = renderReport(await parsedReport());

  assert.match(html, /<blockquote>/);
  assert.ok(html.includes(QUOTE));
  assert.ok(html.includes(SOURCE_ID));
  assert.ok(html.includes(SOURCE_VERSION_ID));
  assert.match(html, /<dt>来源<\/dt>/);
  assert.match(html, /<dt>版本<\/dt>/);
  assert.match(html, /<dt>文件<\/dt>/);
  assert.match(html, /<dt>提交<\/dt>/);
  assert.match(html, /<dt>行<\/dt>/);
  assert.match(html, /行 3-3/);
  assert.match(html, /<dt>快照<\/dt>/);
  assert.ok(html.includes(SNAPSHOT_SHA256));
  assert.ok(html.includes(`https://github.com/example/synthetic-repo/blob/${COMMIT_SHA}/README.md#L3-L3`));
  assert.ok(html.includes("README.md"));
  assert.ok(html.includes(COMMIT_SHA));
  // The product-facing header keeps preparation language and the real goal.
  assert.match(html, /资料摘录整理/);
  assert.match(html, /不是岗位能力诊断/);
  assert.match(html, /资料摘录/);
  assert.ok(html.includes(GOAL));
  // The locator block must not leak raw JSON as a fallback when fields exist.
  assert.equal(html.includes("未提供"), false);
});

test("renders an explicit unknown result when claims are empty", async () => {
  const payload = succeededReport();
  payload.body_json.claims = [];
  payload.body_json.unknowns = ["No verifiable in-workspace evidence was retrieved."];
  payload.citations = [];
  let report: ResearchReport | undefined;
  await withResponse(payload, async () => { report = await fetchResearchReport(TASK_ID); });
  const html = renderReport(report!);

  assert.match(html, /当前没有可核验的内容/);
  assert.match(html, /尚未确认/);
  assert.ok(html.includes("No verifiable in-workspace evidence was retrieved."));
  assert.equal((html.match(/<article /g) ?? []).length, 0);
  assert.equal((html.match(/<blockquote>/g) ?? []).length, 0);
  // An empty result must never look like a completed finding.
  assert.equal(html.includes("资料事实"), false);
});

test("does not expose internal adapter names in the preparation result", async () => {
  const payload = succeededReport();
  payload.body_json.adapter = "provider-v2";
  let report: ResearchReport | undefined;
  await withResponse(payload, async () => { report = await fetchResearchReport(TASK_ID); });
  const html = renderReport(report!);
  assert.match(html, /面试报告/);
  assert.equal(html.includes("provider-v2"), false);
});

test("renders untrusted claim, quote and unknown text as escaped data", async () => {
  const payload = succeededReport();
  const hostile = "<script>alert('synthetic')</script>";
  payload.body_json.claims[0].text = `${hostile} claim`;
  payload.citations[0].quote = `${hostile} quote`;
  payload.body_json.unknowns = [hostile];
  let report: ResearchReport | undefined;
  await withResponse(payload, async () => { report = await fetchResearchReport(TASK_ID); });
  const html = renderReport(report!);

  assert.equal(html.includes("<script>"), false);
  assert.match(html, /&lt;script&gt;/);
  // 引文经过 readableQuote 去除标签后展示，标签本身不再出现；结论与未确认项仍按转义文本输出。
  assert.match(html, /alert\(&#x27;synthetic&#x27;\) quote/);
  assert.equal((html.match(/&lt;script&gt;/g) ?? []).length, 2);
});

test("shows a quote once when it is identical to its claim text, and separately when it differs", async () => {
  const same = await parsedReport();
  assert.equal(same.citations[0]!.quote, same.body_json.claims[0]!.text);
  const sameHtml = renderReport(same);
  assert.equal(sameHtml.split(QUOTE).length - 1, 1);
  assert.match(sameHtml, /原文出处/);
  assert.match(sameHtml, /<dt>来源<\/dt>/);
  assert.ok(exportReportMarkdown(same).split("\n").includes(`> ${QUOTE}`));

  const payload = succeededReport();
  payload.body_json.claims[0].text = "A synthetic summary that differs from the quote.";
  let report: ResearchReport | undefined;
  await withResponse(payload, async () => { report = await fetchResearchReport(TASK_ID); });
  const html = renderReport(report!);
  assert.ok(html.includes(QUOTE));
  assert.ok(html.includes("A synthetic summary that differs from the quote."));
  assert.match(html, /来源原文/);
});

test("rendering a report is passive and never starts network requests", async () => {
  const report = await parsedReport();
  globalThis.fetch = () => { throw new Error("Rendering must not request a network resource"); };
  try {
    const html = renderReport(report);
    assert.ok(html.length > 0);
    assert.doesNotMatch(html, /<form|<script|<iframe|<img/);
    assert.match(html, /type="button"/);
    assert.match(html, /rel="noopener noreferrer"/);
  } finally { globalThis.fetch = originalFetch; }
});
