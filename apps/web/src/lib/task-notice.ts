import { createElement } from "react";
import type { ResearchStatus } from "./research-api.ts";

type TaskState = Pick<ResearchStatus, "status" | "error_code" | "delivery_recovery" | "retry_available">;
type Explanation = readonly [reason: string, nextStep: string];

export function statusLabel(value: string): string {
  const labels = new Map([
    ["waiting_user", "等待你确认"], ["queued", "排队中"], ["running", "执行中"],
    ["retry_wait", "等待恢复"], ["reconciling", "结果未返回"], ["paused", "已暂停"],
    ["succeeded", "已完成"], ["partial", "部分完成"], ["failed", "失败"], ["cancelled", "已取消"],
  ]);
  return labels.get(value) ?? "状态不可识别";
}

const failureLabels = new Map([
  ["read_failure", "来源文档读取失败"],
  ["network_timeout", "网络超时"],
  ["body_timeout", "读取正文超时"],
  ["dns_failure", "域名解析失败"],
  ["tls_failure", "安全连接校验失败"],
  ["source_not_allowed", "来源不在允许范围"],
  ["address_not_allowed", "来源地址未通过安全检查"],
  ["redirect_denied", "来源发生跳转"],
  ["invalid_sources", "来源列表未通过校验"],
  ["sources_required", "缺少来源"],
  ["object_stage_failed", "来源保存未完成"],
  ["database_publication_failed", "发布结果未确认"],
  ["task_timeout", "超出时间预算"],
  ["worker_lost", "执行进程中断"],
  ["model_key_required", "未配置模型密钥"],
  ["model_provider_changed", "模型设置已变化，请重新确认方案"],
  ["model_key_invalid", "模型密钥未通过校验"],
  ["model_network_disabled", "未开启联网授权"],
  ["model_config_invalid", "模型配置已不在支持范围"],
  ["model_config_mismatch", "模型配置与方案不一致"],
  ["model_result_unknown", "模型结果未返回"],
  ["model_output_rejected", "模型输出未通过校验"],
  ["model_http_error", "模型服务返回异常"],
  ["model_connect_timeout", "连接模型服务超时"],
  ["model_input_too_large", "请求内容超出上限"],
  ["model_budget_exceeded", "超出已确认的额度"],
  ["model_evidence_missing", "没有可引用的资料"],
  ["model_response_too_large", "模型返回内容超出上限"],
  ["model_result_invalid", "模型结果未通过校验"],
  ["model_call_consumed", "本次授权已用完"],
  ["model_permit_consumed", "发送许可已用完"],
  ["model_permit_expired", "发送许可已过期"],
  ["model_plan_required", "缺少已确认的方案"],

]);

/* 恢复页「处理详情」原本直接把 status.error_code 印给用户（如
   model_key_required）。正文已经解释过原因，原始错误码对用户没有意义，
   只会让人以为自己看不懂。这里只给出可读的名字，未知的一律不展示。 */
export function failureLabel(code: string | null): string {
  if (!code) return "无";
  return failureLabels.get(code) ?? "未归类的中断原因";
}

// Trusted display constants only. Exact Map lookup also rejects inherited property names.
const explanations = new Map<string, Explanation>([
  ["read_failure", ["来源文档无法读取，因此研究报告未生成，也不会显示。", "请核对资料链接是否指向公开可读的 Markdown 文件，然后新建任务或重试任务。"]],
  ["network_timeout", ["连接或读取公开来源超时。", "请保留这条任务的编号，确认网络与资料可用后再决定是否重试。"]],
  ["body_timeout", ["公开来源正文未在允许时间内读完。", "请检查资料文件大小与可用性，保留这条任务的编号供维护者核查。"]],
  ["dns_failure", ["无法解析公开来源的网络地址。", "请联系维护者检查网络解析，恢复后再决定是否重试。"]],
  ["tls_failure", ["公开来源的安全连接校验失败。", "请联系维护者检查证书与连接环境，保持安全校验开启。"]],
  ["source_not_allowed", ["来源地址不在允许范围内。", "请检查资料链接是否为系统支持的公开仓库 Markdown 地址。"]],
  ["address_not_allowed", ["来源解析出的地址未通过公网安全检查。", "请保留这条任务的编号，联系维护者核查来源与解析记录，不要绕过安全限制。"]],
  ["redirect_denied", ["来源要求跳转，当前读取策略不允许跟随跳转。", "请把资料链接换成不跳转的公开 Markdown 直达地址。"]],
  ["invalid_sources", ["研究来源列表未通过校验。", "请检查资料链接：需要 1–3 个互不重复的公开 Markdown 地址。"]],
  ["sources_required", ["研究任务缺少公开来源。", "请检查资料或研究计划中的公开来源列表。"]],
  ["object_stage_failed", ["来源对象保存或回读验证失败，可能留有部分对象。", "请保留这条任务的编号，由维护者核对存储状态与已有对象后再决定后续操作。"]],
  ["database_publication_failed", ["来源发布未能确认完成，数据库提交结果可能未知。", "请先检查当前任务与发布记录，由维护者核对已有数据，避免直接重复写入。"]],
  ["task_timeout", ["研究已达到本次设置的时间预算。", "请检查任务记录与现有结果，缩小研究范围或审阅时间预算后再决定后续操作。"]],
  ["worker_lost", ["执行进程失去有效租约，本次运行被标记为失败；这不代表后台进程已完全停止。", "请先核对运行状态和已有记录；符合条件时可在下方创建一次新的运行。"]],
  ["model_output_rejected", ["模型返回的内容没有通过结构校验，本次未写入报告。", "这通常是模型单次输出不稳定所致。已确认的计划和回答会保留；可在上方“失败与恢复”查看是否符合重新执行条件。"]],
  ["model_result_unknown", ["模型请求已经发出，但没有收到可用结果。", "可以结束这次准备并保留记录与费用凭据，再按相同岗位重新准备；不会重复调用模型。"]],
  ["model_provider_changed", ["本次授权的模型设置已变化，任务已停止。", "请按同一岗位重新准备并确认当前模型设置。"]],
  ["model_config_mismatch", ["模型配置与已确认的方案不一致，本次请求没有发出。", "请核对当前模型配置后重试；已确认的计划和回答会保留。"]],
  ["model_binding_mismatch", ["运行与模型授权的绑定关系不一致，本次请求没有发出。", "请保留这条任务的编号并重试；如仍失败，请联系维护者核对授权记录。"]],
  ["model_payload_mismatch", ["模型请求内容与已确认的方案摘要不一致，本次请求没有发出。", "请保留这条任务的编号并重试；如仍失败，请联系维护者核对方案版本。"]],
  ["model_input_invalid", ["准备内容未通过模型输入校验，本次请求没有发出。", "请检查岗位、背景和来源信息后重新准备。"]],
  ["model_quote_mismatch", ["模型引用的原文与来源不一致，本次未写入报告。", "请重试；如连续失败，请核对来源文档是否完整可读。"]],
  ["model_claim_invalid", ["模型给出的结论未通过结构校验，本次未写入报告。", "请重试；已确认的计划和回答会保留。"]],
  ["model_reference_rejected", ["模型返回的引用未通过校验，本次未写入报告。", "请重试；如连续失败，请核对来源是否可读取。"]],
  ["model_extract_mismatch", ["模型提取的内容与来源不一致，本次未写入报告。", "请重试；如连续失败，请核对来源文档是否完整。"]],
  ["model_key_required", ["系统还没有配置可用的模型密钥，所以这次没有发出模型请求，也没有产生费用。", "已确认的方案和回答都保留着。配置好模型密钥后，按相同岗位重新准备即可。"]],
  ["model_key_invalid", ["已配置的模型密钥没有通过校验，所以这次没有发出模型请求，也没有产生费用。", "已确认的方案和回答都保留着。换一个有效的模型密钥后，按相同岗位重新准备。"]],
  ["model_network_disabled", ["已确认的方案没有开启联网授权，所以这次没有发出模型请求。", "请回到方案页重新确认授权范围后再执行；已提交的回答会保留。"]],
  ["model_config_invalid", ["方案里的模型配置已不在系统支持的范围内，所以这次没有发出模型请求。", "请按相同岗位重新准备，让系统生成一版新的方案；已有记录会保留。"]],
  ["model_connect_timeout", ["连接模型服务超时，这次请求没有发出，也没有产生费用。", "确认网络正常后，按相同岗位重新准备；已有记录会保留。"]],
  ["model_http_error", ["模型服务没有正常返回结果，这次没有生成报告。", "请保留这条任务的编号，让维护者核对模型服务状态与授权额度后再重新准备。"]],
  ["model_input_too_large", ["这次要发给模型的内容超过了单次请求的大小上限，请求没有发出。", "请减少本次准备的岗位要求或补充内容后，按相同岗位重新准备。"]],
  ["model_budget_exceeded", ["这次要发给模型的内容超出了已确认的额度范围，请求没有发出。", "请缩小本次准备的范围后，按相同岗位重新准备；已有记录会保留。"]],
  ["model_evidence_missing", ["这次准备没有找到可引用的资料，所以没有生成报告。", "请先为这个岗位补充或换一批更匹配的资料，再按相同岗位重新准备。"]],
  ["model_response_too_large", ["模型返回的内容超过了单次可接收的大小上限，这次未写入报告。", "请缩小本次准备的范围后重新准备；如仍失败，请保留任务编号让维护者核查。"]],
  ["model_response_type", ["模型返回的内容不是系统可读取的格式，这次未写入报告。", "这通常是模型服务单次返回异常。请按相同岗位重新准备；如连续失败，请让维护者核查模型服务。"]],
  ["model_response_encoding", ["模型返回的内容使用了系统不支持的压缩方式，这次未写入报告。", "请按相同岗位重新准备；如连续失败，请让维护者核查模型服务。"]],
  ["model_response_framing", ["模型返回的内容长度信息不完整，这次未写入报告。", "请按相同岗位重新准备；如连续失败，请让维护者核查模型服务。"]],
  ["model_result_invalid", ["模型返回的结果没有通过系统校验，这次未写入报告。", "这通常是模型单次输出不稳定所致。请按相同岗位重新准备；如连续失败，请让维护者核查。"]],
  ["model_call_consumed", ["这次准备的上一次模型请求已经用掉了本次授权，系统没有再发出请求。", "请按相同岗位重新准备，系统会生成一版新的方案和授权。"]],
  ["model_evidence_unavailable", ["这次准备引用的资料无法回读，所以没有生成报告。", "请核对资料是否仍然可用，再按相同岗位重新准备。"]],
  ["model_evidence_binding_mismatch", ["这次准备引用的资料与已确认的方案不一致，请求没有发出。", "请按相同岗位重新准备，让系统重新核对资料；已有记录会保留。"]],
  ["model_lease_binding_mismatch", ["执行进程与本次模型授权的绑定已失效，这次没有生成报告。", "请按相同岗位重新准备；如仍失败，请保留任务编号让维护者核查。"]],
  ["model_plan_required", ["这次执行缺少已确认的方案，请求没有发出。", "请回到方案页确认方案后再执行。"]],
  ["model_checkpoint_incompatible", ["已保存的执行进度与当前方案不一致，这次无法继续。", "请按相同岗位重新准备；原有记录会保留，不会被改写。"]],
  ["model_ledger_inconsistent", ["这次准备的用量记录与实际执行不一致，系统已停止这次准备。", "请保留这条任务的编号，让维护者核对用量记录后再决定是否重新准备。"]],
  ["model_timeout_precision", ["这次准备的时间设置精度超出系统支持范围，请求没有发出。", "请回到方案页重新确认时间设置后再执行。"]],
  ["model_permit_consumed", ["这次准备的发送许可已经用掉，系统没有再发出请求。", "请按相同岗位重新准备，系统会生成一版新的方案和授权。"]],
  ["model_permit_expired", ["这次准备的发送许可已过期，请求没有发出。", "请按相同岗位重新准备，系统会生成一版新的方案和授权。"]],
]);
// 检索错误在运行页与恢复详情共享原因及处理方式。
for (const [code, label, explanation] of [
  ["object_read_unavailable", "资料读取超时或暂时不可用", ["暂时无法读取已保存的资料。", "请在存储服务恢复后重新核对资料。"]],
  ["model_unavailable", "检索配置未加载", ["执行进程未读取到检索模型配置。", "请核对模型设置中的检索配置及 Worker 启动环境。"]],
  ["embedding_credentials_missing", "检索密钥未配置", ["检索服务缺少密钥。", "请联系维护者核对检索服务的密钥配置。"]],
  ["embedding_api_unavailable", "检索服务不可用", ["检索服务暂时无法连接。", "请稍后重试，若持续失败请核对服务地址和网络。"]],
  ["embedding_api_rejected", "检索请求被拒绝", ["检索服务拒绝了请求。", "请核对检索模型、接口地址和密钥权限。"]],
  ["embedding_api_invalid_response", "检索响应无效", ["检索服务返回的数据格式异常。", "请联系维护者核对接口格式和向量维度。"]],
  ["embedding_rate_limited", "检索请求受限", ["检索请求超过服务限额。", "请稍后重试或核对服务额度。"]],
  ["embedding_configuration_mismatch", "检索维度不匹配", ["当前模型与已存的向量维度不匹配。", "请联系维护者确认索引对应的模型和维度。"]],
  ["embedding_configuration_unavailable", "检索索引不可用", ["当前检索模型没有可用索引。", "请联系维护者核对资料入库时使用的模型和维度。"]],
  ["embedding_proxy_invalid", "检索代理无效", ["检索代理地址无法使用。", "请核对检索代理设置，确认执行进程可访问代理服务。"]],
  ["embedding_endpoint_invalid", "检索地址无效", ["检索接口地址无法使用。", "请核对检索服务的 HTTPS 地址。"]],
  ["embedding_provider_invalid", "检索服务商无效", ["当前检索服务商不受支持。", "请核对检索模型的服务商配置。"]],
  ["embedding_dimension_invalid", "检索维度无效", ["配置的向量维度无效。", "请核对检索模型支持的向量维度。"]],
  ["embedding_model_invalid", "检索模型无效", ["检索模型名称无效。", "请核对检索服务中的模型名称。"]],
  ["embedding_model_missing", "本地检索模型缺失", ["执行进程无法读取本地检索模型。", "请核对模型目录、文件和读取权限。"]],
] as const) {
  failureLabels.set(code, label);
  explanations.set(code, explanation);
}

const unknown: Explanation = [
  "这次准备没有完成，系统也没能判断出具体原因。",
  "已确认的方案和回答都保留着，可以按相同岗位重新准备。如果连续出现，请保留这条任务的编号，交给维护者核对运行记录。",
];

export function failureAdvice(code: string): Explanation {
  return explanations.get(code) ?? unknown;
}

const NOTICE = "block my-4 rounded-control bg-surface-row px-4 py-3 text-13 leading-normal text-ink-secondary [&_p+p]:mt-2";

function noticeFor(status: TaskState | null, retryHint: "recovery" | "inline") {
  if (!status) return null;
  if (status.status !== "paused" && status.status !== "cancelled" &&
      status.delivery_recovery && status.delivery_recovery.status !== "none") {
    const detail = status.delivery_recovery.status === "scheduled"
      ? "恢复投递已记录，等待 dispatcher 发送。"
      : status.delivery_recovery.status === "waiting"
        ? "任务恢复投递尚未确认，系统正在等待下一次检查。"
        : `自动恢复次数已耗尽（${status.delivery_recovery.attempts}/${status.delivery_recovery.limit}）。`;
    return createElement("p", { className: NOTICE, role: "status" }, detail);
  }
  if (status.status === "paused" || status.status === "cancelled") {
    return createElement("p", { className: NOTICE, role: "status" }, status.status === "paused"
      ? "任务已暂停，准备尚未完成。请核对当前状态后选择继续执行或取消任务。"
      : "任务已取消，准备尚未完成。已有记录会保留，随时可以按相同岗位重新准备。");
  }
  if (status.status === "reconciling") {
    // UNKNOWN is authoritative: the model result cannot be established, the
    // reservation is kept and nothing may be re-sent from this view.
    return createElement("p", { className: NOTICE, role: "status" },
      "这次分析结果没有返回，本次不会生成报告，也不会自动重试。你可以按相同岗位重新准备，原任务记录会保留。");
  }
  if (status.status === "failed" && status.retry_available) {
    const retryLocation = retryHint === "inline"
      ? "在下方确认后重新执行。"
      : "请点击上方“失败与恢复”，在恢复页确认后重新执行。";
    return createElement("div", { className: NOTICE, role: "alert" },
      createElement("p", null, status.error_code === "worker_lost"
        ? `执行进程失去有效租约，本次运行已失败。${retryLocation}`
        : `这次准备没有完成，但当前记录符合重新执行的条件。${retryLocation}`),
      createElement("p", null, "已有记录会保留，系统会创建一条关联的新运行。"));
  }
  if (status.status !== "failed" || !status.error_code) return null;
  const [reason, nextStep] = failureAdvice(status.error_code);
  return createElement("div", { className: NOTICE, role: "alert" },
    createElement("p", null, status.error_code === "model_result_unknown" ? `本次准备已结束：${reason}` : `研究未完成：${reason}`),
    createElement("p", null, `下一步：${nextStep}`));
}

export function hasTaskNotice(status: TaskState | null): boolean {
  return noticeFor(status, "recovery") !== null;
}

// A pure component, written without JSX so the existing Node strip-types runner can render it.
export default function TaskNotice({
  status,
  retryHint = "recovery",
}: {
  status: TaskState | null;
  retryHint?: "recovery" | "inline";
}) {
  return noticeFor(status, retryHint);
}
