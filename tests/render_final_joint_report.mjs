import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createElement } from "../apps/web/node_modules/react/index.js";
import { renderToStaticMarkup } from "../apps/web/node_modules/react-dom/server.node.js";
import ReportView from "../apps/web/src/lib/report-view.ts";

const report = JSON.parse(readFileSync(process.argv[2], "utf8"));
const markup = renderToStaticMarkup(createElement(ReportView, { report }));
const expected = [
  report.body_json.goal,
  ...report.body_json.claims.map((claim) => claim.text),
  ...report.citations.map((citation) => citation.quote),
  report.publication.operation_id,
  report.publication.result_sha256,
  report.publication.readback_sha256,
];
for (const citation of report.citations) {
  const locator = citation.locator_json;
  expected.push(
    locator.source.path,
    locator.source.commit_sha,
    locator.snapshot_sha256,
  );
}
const escape = (value) => String(value)
  .replaceAll("&", "&amp;")
  .replaceAll("<", "&lt;")
  .replaceAll(">", "&gt;")
  .replaceAll('"', "&quot;")
  .replaceAll("'", "&#x27;");
for (const value of expected) {
  assert.ok(markup.includes(escape(value)), `missing Web report value: ${value}`);
}
assert.match(markup, /publication-provenance/);
assert.match(markup, /citation-copy/);
console.log(JSON.stringify({
  status: "PASS",
  claims: report.body_json.claims.length,
  citations: report.citations.length,
  markup_bytes: markup.length,
}));
