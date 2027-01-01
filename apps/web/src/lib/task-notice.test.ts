// Synthetic task states only; no real API, worker, source or model is exercised.
import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import TaskNotice, { failureLabel, statusLabel } from "./task-notice.ts";

test("recovery details never print a raw error code to the user", () => {
  // 「处理详情」原本直接展示 status.error_code；未知码必须同样落到有界的可读文案。
  assert.equal(failureLabel("model_key_required"), "未配置模型密钥");
  assert.match(failureLabel("model_provider_changed"), /重新确认方案/);
  assert.equal(failureLabel("read_failure"), "来源文档读取失败");
  assert.equal(failureLabel(null), "无");
  assert.equal(failureLabel(""), "无");
  for (const code of ["__proto__", "constructor", "toString", "<script>synthetic-secret</script>"]) {
    assert.equal(failureLabel(code), "未归类的中断原因");
  }
  for (const code of ["model_key_required", "worker_lost", "task_timeout"]) {
    assert.ok(!failureLabel(code).includes(code), code);
  }
});

test("retry_wait is displayed as pending retry and unknown names stay bounded", () => {
  assert.equal(statusLabel("retry_wait"), "等待恢复");
  assert.equal(statusLabel("toString"), "状态不可识别");
});

test("status labels stay consistent with catalog filters and status badges", () => {
  assert.equal(statusLabel("waiting_user"), "等待你确认");
  assert.equal(statusLabel("running"), "执行中");
  assert.equal(statusLabel("reconciling"), "结果未返回");
  assert.equal(statusLabel("succeeded"), "已完成");
  assert.equal(statusLabel("partial"), "部分完成");
  assert.equal(statusLabel("failed"), "失败");
});

function render(
  status: string,
  error_code: string | null,
  delivery_recovery: { status: "none" | "scheduled" | "waiting" | "exhausted"; attempts: number; limit: number; last_attempt_at: string | null } | null = null,
  retry_available = false,
) {
  return renderToStaticMarkup(createElement(TaskNotice, { status: { status, error_code, delivery_recovery, retry_available } }));
}

test("shows scheduled, waiting and exhausted delivery recovery without changing task state", () => {
  const recovery = (status: "scheduled" | "waiting" | "exhausted") => ({
    status, attempts: 5, limit: 5, last_attempt_at: "2026-11-08T09:00:00Z",
  });
  assert.match(render("running", null, recovery("scheduled")), /恢复投递已记录/);
  assert.match(render("running", null, recovery("waiting")), /尚未确认/);
  assert.ok(render("failed", "worker_lost", recovery("exhausted")).includes("自动恢复次数已耗尽（5/5）"));
});

test("pause and cancellation remain authoritative over stale recovery summaries", () => {
  const staleRecovery = { status: "scheduled" as const, attempts: 1, limit: 5, last_attempt_at: null };
  assert.match(render("paused", null, staleRecovery), /任务已暂停/);
  assert.match(render("cancelled", null, staleRecovery), /任务已取消/);
  assert.doesNotMatch(render("paused", null, staleRecovery), /恢复投递已记录/);
  assert.doesNotMatch(render("cancelled", null, staleRecovery), /恢复投递已记录/);
});

test("renders source/network failures with an explanation and an actionable next step", () => {
  const cases = [
    ["read_failure", "来源文档无法读取", "公开可读的 Markdown 文件"],
    ["network_timeout", "连接或读取公开来源超时", "确认网络与资料可用"],
    ["body_timeout", "正文未在允许时间内读完", "检查资料文件大小"],
    ["dns_failure", "无法解析公开来源", "检查网络解析"],
    ["tls_failure", "安全连接校验失败", "保持安全校验开启"],
    ["source_not_allowed", "来源地址不在允许范围", "系统支持的公开仓库"],
    ["address_not_allowed", "未通过公网安全检查", "不要绕过安全限制"],
    ["redirect_denied", "不允许跟随跳转", "Markdown 直达地址"],
    ["invalid_sources", "来源列表未通过校验", "互不重复"],
    ["sources_required", "缺少公开来源", "检查资料或研究计划"],
  ];
  for (const [code, reason, nextStep] of cases) {
    const html = render("failed", code!);
    assert.match(html, /role="alert"/);
    assert.ok(html.includes(reason!), code);
    assert.ok(html.includes("下一步：") && html.includes(nextStep!), code);
    assert.ok(!html.includes(code!), "raw error code must not be rendered");
    if (code === "read_failure") {
      assert.match(html, /研究报告未生成，也不会显示/);
      assert.doesNotMatch(html, /https?:\/\/|DNS|证书|解析|异常|stack/i);
    }
  }
});

test("preserves storage, local retrieval model, budget and worker uncertainty explanations", () => {
  const object = render("failed", "object_stage_failed");
  assert.match(object, /可能留有部分对象/);
  assert.match(object, /核对存储状态与已有对象/);
  const database = render("failed", "database_publication_failed");
  assert.match(database, /提交结果可能未知/);
  assert.match(database, /先检查当前任务与发布记录/);
  assert.match(database, /避免直接重复写入/);
  assert.doesNotMatch(database, /已回滚|重新提交|重试/);
  const model = render("failed", "model_unavailable");
  assert.match(model, /执行进程未读取到检索模型配置/);
  assert.match(model, /Worker 启动环境/);
  assert.match(render("failed", "embedding_api_rejected"), /密钥权限/);
  assert.match(render("failed", "embedding_proxy_invalid"), /代理设置/);
  assert.equal(failureLabel("embedding_endpoint_invalid"), "检索地址无效");
  assert.match(render("failed", "embedding_rate_limited"), /服务限额/);
  assert.match(render("failed", "embedding_configuration_mismatch"), /向量维度/);
  assert.doesNotMatch(model, /付费|LLM|大语言模型/);
  const budget = render("failed", "task_timeout");
  assert.match(budget, /时间预算/);
  assert.match(budget, /缩小研究范围/);
  const worker = render("failed", "worker_lost");
  assert.match(worker, /不代表后台进程已完全停止/);
  assert.match(worker, /核对运行状态和已有记录/);
  const retryable = render("failed", "worker_lost", null, true);
  assert.match(retryable, /失败与恢复/);
  assert.match(retryable, /恢复页确认后重新执行/);
  const configRetry = render("failed", "model_config_mismatch", null, true);
  assert.match(configRetry, /符合重新执行的条件/);
  assert.match(configRetry, /关联的新运行/);
  assert.doesNotMatch(configRetry, /model_config_mismatch/);
  const closed = render("failed", "model_result_unknown");
  assert.match(closed, /本次准备已结束：模型请求已经发出，但没有收到可用结果/);
  assert.match(closed, /结束这次准备并保留记录与费用凭据/);
  assert.doesNotMatch(closed, /联系维护者|研究未完成/);
  const rejected = render("failed", "model_output_rejected");
  assert.match(rejected, /失败与恢复/);
  assert.match(rejected, /符合重新执行条件/);
  assert.doesNotMatch(rejected, /新建一次准备/);
});

test("recovery page keeps the inline retry hint", () => {
  const html = renderToStaticMarkup(createElement(TaskNotice, {
    status: {
      status: "failed",
      error_code: "model_config_mismatch",
      delivery_recovery: null,
      retry_available: true,
    },
    retryHint: "inline",
  }));
  assert.match(html, /在下方确认后重新执行/);
  assert.doesNotMatch(html, /失败与恢复/);
});

test("all other error codes use the same bounded safe fallback", () => {
  const expected = render("failed", "unknown_code");
  for (const code of [
    "__proto__", "constructor", "toString", "read_failure_private_detail",
    "https://user:synthetic-secret@example.invalid/?token=synthetic-token",
    "<script>synthetic-secret</script>", "private-detail".repeat(100_000),
  ]) {
    assert.equal(render("failed", code), expected);
  }
  assert.match(expected, /没能判断出具体原因/);
  assert.match(expected, /可以按相同岗位重新准备/);
  assert.match(expected, /保留这条任务的编号/);
  assert.ok(expected.length < 800);
  assert.doesNotMatch(expected, /secret|token|private|<script/);
});

test("model credential and transport failures explain what happened and what to do next", () => {
  const cases = [
    ["model_key_required", /还没有配置可用的模型密钥/, /没有发出模型请求/, /配置好模型密钥后/],
    ["model_key_invalid", /没有通过校验/, /没有发出模型请求/, /换一个有效的模型密钥/],
    ["model_network_disabled", /没有开启联网授权/, /没有发出模型请求/, /重新确认授权范围/],
    ["model_connect_timeout", /连接模型服务超时/, /没有产生费用/, /确认网络正常后/],
    ["model_evidence_missing", /没有找到可引用的资料/, /没有生成报告/, /补充或换一批更匹配的资料/],
    ["model_budget_exceeded", /超出了已确认的额度范围/, /请求没有发出/, /缩小本次准备的范围/],
    ["model_input_too_large", /超过了单次请求的大小上限/, /请求没有发出/, /减少本次准备的岗位要求/],
    ["model_plan_required", /缺少已确认的方案/, /请求没有发出/, /回到方案页确认方案/],
  ] as const;
  for (const [code, reason, state, nextStep] of cases) {
    const html = render("failed", code);
    assert.match(html, /role="alert"/);
    assert.match(html, reason);
    assert.match(html, state);
    assert.match(html, /下一步：/);
    assert.match(html, nextStep);
    assert.ok(!html.includes(code), "raw error code must not be rendered");
  }
  // A missing key must never be reported as an unexplained error or as a charge.
  const missingKey = render("failed", "model_key_required");
  assert.doesNotMatch(missingKey, /没能判断出具体原因|暂时无法解释/);
  assert.match(missingKey, /没有产生费用/);
  assert.match(missingKey, /方案和回答都保留着/);
});

test("non-failed states and empty error codes do not render failure alerts", () => {
  assert.equal(renderToStaticMarkup(createElement(TaskNotice, { status: null })), "");
  for (const state of ["waiting_user", "queued", "running", "succeeded", "partial"]) {
    assert.equal(render(state, "read_failure"), "");
    assert.equal(render(state, null), "");
  }
  assert.equal(render("failed", null), "");
  assert.equal(render("failed", ""), "");
});

test("paused and cancelled states keep control semantics and ignore raw errors", () => {
  for (const state of ["paused", "cancelled"]) {
    const html = render(state, "<script>synthetic-secret</script>");
    assert.match(html, /role="status"/);
    assert.match(html, state === "paused" ? /任务已暂停，准备尚未完成/ : /任务已取消，准备尚未完成/);
    assert.doesNotMatch(html, /role="alert"|synthetic-secret|<script|研究未完成：/);
    assert.equal(render(state, null), html);
  }
});

test("cancelled notice tells the user what happens next instead of pointing at technical fields", () => {
  const html = render("cancelled", null);
  assert.match(html, /已有记录会保留/);
  assert.match(html, /随时可以按相同岗位重新准备/);
  assert.doesNotMatch(html, /技术信息|任务编号|维护者/);
});

test("reconciling shows a read-only uncertainty notice and never a failure alert", () => {
  const html = render("reconciling", "model_result_unknown");
  assert.match(html, /role="status"/);
  assert.match(html, /分析结果没有返回/);
  assert.match(html, /不会自动重试/);
  assert.doesNotMatch(html, /role="alert"|研究未完成：/);
  assert.doesNotMatch(html, /model_result_unknown/);
  assert.doesNotMatch(html, /<button|<a\b|<form/);
  // Untrusted or missing error codes must not change this projection.
  assert.equal(render("reconciling", "<script>synthetic-secret</script>"), html);
  assert.equal(render("reconciling", null), html);
});

test("rendering notices is passive and never starts network requests", () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = () => { throw new Error("Static rendering must not request a network resource"); };
  try {
    for (const code of ["read_failure", "model_unavailable", "database_publication_failed", "worker_lost", "unknown"]) {
      const html = render("failed", code);
      assert.doesNotMatch(html, /<button|<a\b|<form|<script/);
    }
  } finally { globalThis.fetch = originalFetch; }
});
