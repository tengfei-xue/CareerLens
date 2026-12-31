import assert from "node:assert/strict";
import test from "node:test";
import { pollDiscoveryRun } from "./job-discovery-poll.ts";

function fakeClock() {
  let clock = 0;
  return { now: () => clock, sleep: async (ms: number) => { clock += ms; } };
}

test("a run that settles reports finished and surfaces every observed state", async () => {
  const states = ["queued", "running", "succeeded"];
  const seen: string[] = [];
  const outcome = await pollDiscoveryRun({
    fetchRun: async () => ({ status: states.shift()!, started_at: null }),
    onRun: (run) => seen.push(run.status),
    isActive: () => true,
    ...fakeClock(),
  });
  assert.equal(outcome, "finished");
  assert.deepEqual(seen, ["queued", "running", "succeeded"]);
});

test("a run still in progress at the deadline reports timeout, never finished", async () => {
  let fetches = 0;
  const outcome = await pollDiscoveryRun({
    fetchRun: async () => { fetches += 1; return { status: "running", started_at: null }; },
    onRun: () => {},
    isActive: () => true,
    ...fakeClock(),
  });
  assert.equal(outcome, "timeout");
  assert.ok(fetches > 1 && fetches < 200);
});

test("an inactive caller stops polling without fetching again", async () => {
  let active = true;
  let fetches = 0;
  const clock = fakeClock();
  const outcome = await pollDiscoveryRun({
    fetchRun: async () => { fetches += 1; return { status: "running", started_at: null }; },
    onRun: () => {},
    isActive: () => active,
    now: clock.now,
    sleep: async (ms) => { await clock.sleep(ms); active = false; },
  });
  assert.equal(outcome, "cancelled");
  assert.equal(fetches, 1);
});

test("a failed status read propagates so the page can show an error", async () => {
  await assert.rejects(pollDiscoveryRun({
    fetchRun: async () => { throw new Error("network"); },
    onRun: () => {},
    isActive: () => true,
    ...fakeClock(),
  }), /network/);
});
