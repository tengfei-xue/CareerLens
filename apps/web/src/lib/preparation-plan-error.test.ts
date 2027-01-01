import assert from "node:assert/strict";
import test from "node:test";
import { ApiError } from "./research-api.ts";
import { confirmationRejected, preparationPlanErrorMessage } from "./preparation-plan-error.ts";

test("authorization denial is not reported as a connection failure", () => {
  const message = preparationPlanErrorMessage(new ApiError(403, "PLAN_AUTHORIZATION_DENIED"));
  assert.match(message, /模型授权已暂停/);
  assert.doesNotMatch(message, /检查连接/);
});

test("other plan failures keep their actionable meanings", () => {
  assert.match(preparationPlanErrorMessage(new ApiError(503, "PREPARATION_MODEL_UNAVAILABLE")), /暂未就绪.*面试模型策略/);
  assert.match(preparationPlanErrorMessage(new ApiError(409, "PLAN_VERSION_CONFLICT")), /版本或状态已变化/);
  assert.match(preparationPlanErrorMessage(new ApiError(404, "PLAN_NOT_FOUND")), /已不可用/);
  assert.match(preparationPlanErrorMessage(new ApiError(403, null)), /没有执行这项操作的权限/);
  assert.match(preparationPlanErrorMessage(new Error("network")), /检查连接/);
});

test("quota and pending answers are not reported as version conflicts", () => {
  const quota = preparationPlanErrorMessage(new ApiError(409, "MODEL_QUOTA_EXCEEDED"));
  assert.match(quota, /模型额度已用完/);
  assert.doesNotMatch(quota, /版本或状态已变化/);
  assert.match(preparationPlanErrorMessage(new ApiError(409, "INTERACTION_ANSWERS_REQUIRED")), /待补充/);
});

test("stale model consent explains that the plan must be rebuilt", () => {
  const message = preparationPlanErrorMessage(new ApiError(409, "MODEL_CONSENT_INVALID"));
  assert.match(message, /模型授权已经更新/);
  assert.match(message, /重建方案/);
  assert.doesNotMatch(message, /版本或状态已变化/);
});


test("a pre-decision policy refusal permits abandonment but a lost response stays uncertain", () => {
  assert.equal(confirmationRejected(new ApiError(503, "PREPARATION_MODEL_UNAVAILABLE")), true);
  assert.equal(confirmationRejected(new ApiError(409, "MODEL_CONSENT_INVALID")), true);
  assert.equal(confirmationRejected(new ApiError(503, "SERVICE_UNAVAILABLE")), false);
  assert.equal(confirmationRejected(new Error("network")), false);
});
