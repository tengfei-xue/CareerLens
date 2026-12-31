/**
 * Standalone contract test for the report Markdown export boundary.
 *
 * Scope: this file tests ONLY `exportReportMarkdown` and `downloadReportMarkdown`
 * from `report-view.ts`. It exists so the export feature has its own auditable
 * test boundary, independent of the shared status/report client test module.
 *
 * Every identifier, digest, quote and offset here is SYNTHETIC. The fixture is a
 * typed `ResearchReport` value built in memory: no fetch, no HTTP, no browser,
 * no DOM and no real personal, credential, workspace or actor data.
 *
 * Markdown safety normalization (escaping and CR/LF flattening) is asserted here
 * as an internal constraint of the export output, not as a separate feature.
 */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { downloadReportMarkdown, exportReportMarkdown } from "./report-view.ts";
import type { ResearchReport } from "./research-api.ts";

const GOAL = "LangGraph";
const SOURCE_ID = "5b0c1f10-0003-4d01-8a01-000000000003";
const SOURCE_VERSION_ID = "5b0c1f10-0004-4d01-8a01-000000000004";
const CHUNK_ID = "5b0c1f10-0005-4d01-8a01-000000000005";
const CLAIM_ID = "5b0c1f10-0006-4d01-8a01-000000000006";
const OPERATION_ID = "5b0c1f10-0008-4d01-8a01-000000000008";
const COMMIT_SHA = "0123456789abcdef0123456789abcdef01234567";
const QUOTE = "Synthetic quote copied from a verified snapshot chunk.";
// Derived so the fixture keeps the backend invariant chunk_sha256 == sha256(quote)
// instead of inventing a digest the real route could never return.
const SNAPSHOT_TEXT = "# Synthetic README\n\n" + QUOTE + "\n";
const QUOTE_START = SNAPSHOT_TEXT.indexOf(QUOTE);
const SNAPSHOT_SHA256 = createHash("sha256").update(SNAPSHOT_TEXT).digest("hex");
const CHUNK_SHA256 = createHash("sha256").update(QUOTE).digest("hex");

function report(): ResearchReport {
  return {
    body_json: {
      schema_version: "research-report-v1",
      adapter: "deepseek-strict-profile-report-v2",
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
        source: {
          repository_uri: "https://github.com/example/synthetic-repo",
          path: "README.md",
          commit_sha: COMMIT_SHA,
        },
        snapshot_sha256: SNAPSHOT_SHA256,
        chunk_sha256: CHUNK_SHA256,
        line_start: 3,
        line_end: 3,
        char_start: QUOTE_START,
        char_end: QUOTE_START + QUOTE.length,
      },
    }],
  };
}

function withPublication(value: ResearchReport): ResearchReport {
  return {
    ...value,
    publication: {
      operation_id: OPERATION_ID,
      result_sha256: "a".repeat(64),
      readback_sha256: "b".repeat(64),
    },
  };
}

function recorder() {
  const events: Array<[string, string]> = [];
  let blob: Blob | undefined;
  return {
    events,
    blob: () => blob,
    platform: {
      createObjectURL: (value: Blob) => {
        blob = value;
        return "blob:synthetic-report";
      },
      clickDownload: (url: string, filename: string) => {
        events.push([url, filename]);
      },
      revokeObjectURL: (url: string) => {
        events.push(["revoked", url]);
      },
    },
  };
}

test("exports goal, claim, citation quote, source version and locator as Markdown", () => {
  const markdown = exportReportMarkdown(report());

  assert.match(markdown, /^# 面试报告$/m);
  assert.match(markdown, /^## 本次准备目标$/m);
  assert.ok(markdown.includes(GOAL));
  assert.match(markdown, /^## 准备内容$/m);
  assert.match(markdown, /^### 结论 1/m);

  assert.ok(markdown.includes("- 来源 ID：" + SOURCE_ID));
  assert.ok(markdown.includes("- 来源版本：" + SOURCE_VERSION_ID));
  assert.ok(markdown.includes("> " + QUOTE));

  assert.ok(markdown.includes("- 文件：README.md"));
  assert.ok(markdown.includes("- 提交：" + COMMIT_SHA));
  assert.ok(markdown.includes("- 行：行 3-3"));
  assert.ok(markdown.includes("- 快照：" + SNAPSHOT_SHA256));
});

test("emits the GitHub permalink for a fully validated locator", () => {
  const markdown = exportReportMarkdown(report());
  const permalink =
    "https://github.com/example/synthetic-repo/blob/" + COMMIT_SHA + "/README.md#L3-L3";

  assert.ok(markdown.includes(permalink));
  assert.ok(markdown.includes("[在 GitHub 中打开](" + permalink + ")"));
});

test("omits the permalink when the locator cannot be safely addressed", () => {
  const value = report();
  const locator = value.citations[0]!.locator_json;
  locator.source = {
    repository_uri: "https://evil.example/github.com/repo",
    path: "../secrets.txt",
    commit_sha: COMMIT_SHA,
  };
  const markdown = exportReportMarkdown(value);

  assert.equal(markdown.includes("在 GitHub 中打开"), false);
  assert.equal(markdown.includes("github.com/example/synthetic-repo"), false);
});

test("includes v2 publication provenance only when the report carries it", () => {
  const withoutProvenance = exportReportMarkdown(report());
  assert.equal(withoutProvenance.includes("Publication provenance"), false);

  const markdown = exportReportMarkdown(withPublication(report()));
  assert.match(markdown, /^## Publication provenance$/m);
  assert.ok(markdown.includes("- 发布操作：" + OPERATION_ID));
  assert.ok(markdown.includes("- 结果摘要：" + "a".repeat(64)));
  assert.ok(markdown.includes("- 回读摘要：" + "b".repeat(64)));
});

test("renders unknowns as escaped list items", () => {
  const value = report();
  value.body_json.unknowns = ["没有足够证据"];
  const markdown = exportReportMarkdown(value);

  assert.match(markdown, /^## 尚未确认$/m);
  assert.ok(markdown.includes("- 没有足够证据"));
});

test("states the empty-claims case instead of emitting an empty section", () => {
  const value = report();
  value.body_json.claims = [];
  value.citations = [];
  const markdown = exportReportMarkdown(value);

  assert.ok(markdown.includes("当前没有可核验的结论。"));
});

test("escapes untrusted Markdown metacharacters so they stay literal text", () => {
  const value = report();
  value.body_json.claims[0]!.text = "<script>alert(1)</script> [x](y)";
  value.citations[0]!.quote = "<img src=x> *bold*";
  const markdown = exportReportMarkdown(value);

  assert.equal(markdown.includes("<script>"), false);
  assert.doesNotMatch(markdown, /(^|[^\\])<img/);
  assert.ok(markdown.includes("\\<script\\>"));
  assert.ok(markdown.includes("\\<img"));
  assert.ok(markdown.includes("\\[x\\]"));
  assert.ok(markdown.includes("\\*bold\\*"));
});

test("flattens CR/LF so injected lines never become Markdown headings or lists", () => {
  const value = report();
  value.body_json.goal = "goal\r\n# FORGED_GOAL";
  value.body_json.claims[0]!.type = "fact\r\n## FORGED_TYPE";
  value.body_json.claims[0]!.text = "start\r\n# FORGED_HEADING\r- FORGED_LIST\nend";
  value.body_json.unknowns = ["unknown\n# FORGED_UNKNOWN"];
  value.citations[0]!.source_id = "source\r\n- FORGED_SOURCE";
  value.citations[0]!.source_version_id = "version\n+ FORGED_VERSION";
  value.citations[0]!.locator_json.snapshot_sha256 = "snapshot\r- FORGED_SNAPSHOT";
  const markdown = exportReportMarkdown(value);

  assert.equal(markdown.includes("\r"), false);
  assert.doesNotMatch(
    markdown,
    /^(?:#{1,6}\s|[-*+]\s|\d+\.\s).*FORGED_(?:GOAL|TYPE|HEADING|LIST|UNKNOWN|SOURCE|VERSION|SNAPSHOT)/m,
  );
  assert.ok(markdown.includes("start \\# FORGED\\_HEADING - FORGED\\_LIST end"));
  assert.ok(markdown.includes("fact \\#\\# FORGED\\_TYPE"));
  assert.ok(markdown.includes("- 来源 ID：source - FORGED\\_SOURCE"));
  assert.ok(markdown.includes("- 来源版本：version \\+ FORGED\\_VERSION"));
  assert.ok(markdown.includes("- 快照：snapshot - FORGED\\_SNAPSHOT"));
  assert.ok(markdown.includes("- unknown \\# FORGED\\_UNKNOWN"));
});

test("downloads the same Markdown as a UTF-8 Markdown Blob and revokes the URL", async () => {
  const value = withPublication(report());
  const sink = recorder();

  downloadReportMarkdown(value, sink.platform);

  assert.deepEqual(sink.events, [
    ["blob:synthetic-report", "research-report.md"],
    ["revoked", "blob:synthetic-report"],
  ]);
  assert.equal(sink.blob()?.type, "text/markdown;charset=utf-8");
  assert.equal(await sink.blob()?.text(), exportReportMarkdown(value));
});

test("revokes the object URL even when the download click throws", () => {
  const revoked: string[] = [];

  assert.throws(() => {
    downloadReportMarkdown(report(), {
      createObjectURL: () => "blob:synthetic-report",
      clickDownload: () => {
        throw new Error("synthetic click failure");
      },
      revokeObjectURL: (url) => revoked.push(url),
    });
  }, /synthetic click failure/);
  assert.deepEqual(revoked, ["blob:synthetic-report"]);
});
