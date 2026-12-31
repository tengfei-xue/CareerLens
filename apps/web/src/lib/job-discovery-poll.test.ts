import assert from "node:assert/strict";
import test from "node:test";
import { discoveryPollDeadline } from "./job-discovery-poll.ts";

const started = Date.parse("2026-11-30T09:26:59+08:00");

test("polling follows the adapter budget from the run start time", () => {
  const now = started + 60_000;
  assert.equal(discoveryPollDeadline("2026-11-30T09:26:59+08:00", now), started + 860_000);
});

test("polling never expires before a newly observed run", () => {
  const now = started + 20 * 60_000;
  assert.equal(discoveryPollDeadline("2026-11-30T09:26:59+08:00", now), now);
});

test("missing start time falls back to a bounded wait", () => {
  assert.equal(discoveryPollDeadline(null, started), started + 800_000);
  assert.equal(discoveryPollDeadline("not-a-date", started), started + 800_000);
});
