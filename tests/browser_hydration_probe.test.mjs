import assert from "node:assert/strict";
import test from "node:test";
import vm from "node:vm";

import { hydrationProbeExpression } from "./browser_hydration_probe.mjs";

test("hydration probe evaluates to a primitive boolean", () => {
  const expression = hydrationProbeExpression();

  const hydrated = vm.runInNewContext(expression, {
    document: { querySelector: () => ({ nodeType: 1 }) },
  });
  const pending = vm.runInNewContext(expression, {
    document: { querySelector: () => null },
  });

  assert.equal(typeof hydrated, "boolean");
  assert.equal(hydrated, true);
  assert.equal(typeof pending, "boolean");
  assert.equal(pending, false);
});
