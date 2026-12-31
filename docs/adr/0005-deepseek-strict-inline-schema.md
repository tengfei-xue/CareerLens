# ADR-0005：DeepSeek 使用内联 Schema 的 strict 工具输出

日期：2026-10-19。状态：S0 实测采用；主业务未开始。

## 授权与版本

用户指定 https://api.deepseek.com、deepseek-flash，累计测试预算不超过人民币 3 元。本机已设置 DEEPSEEK_API_KEY，仅进程内读取，不读取其他应用凭据，不保存密钥。仅发送固定合成岗位文本。

GET /models 实际返回 deepseek-flash。官方当日价格页说明别名对应 DeepSeek-V4.1-Flash-1017；实际响应 model 字段仅返回 deepseek-flash，不能声称服务端不可变权重版本已被锁住。后续使用同一别名仍须回归。

## 实际兼容性与决策

1. `POST /chat/completions` + `response_format.type=json_schema`：真实返回 400，提示该 response_format 尚不可用。原有通用探针不能直接作为 DeepSeek 适配器。
2. `POST /beta/chat/completions` + `tools[].function.strict=true` + Pydantic 原始 `$defs/$ref`：三次 HTTP 200，返回字段却是 text/type 等，而非 term/priority/quote/source_version；三次均被 Pydantic 拒绝。服务端 strict 标志不能代替客户端校验。
3. 同一接口把嵌套 Requirement 的 `$ref` 展开为内联 Schema，保留 required、extra=forbid、类型和枚举：三次均通过 Pydantic、原文引用存在性及合成 JD 的明确要求/加分项检查。
4. max_tokens=1 的真实调用返回 finish_reason=length，客户端拒绝，不发布半截结果。该实验使用原引用 Schema，与内联版本共享同一 decoder；没有额外声称两种 Schema 的截断都已分别实测。

采用第 3 种作为 S0 的 DeepSeek 输出适配器。工具名 submit_extraction 仅承载返回数据，没有工具实现、外部执行或发送工具结果的第二轮请求。禁用 thinking，显式 max_tokens=600，不传不兼容的 max_completion_tokens，不自动重试。未回退到 json_object，也未把错误字段重命名来绕过校验。

这只能证明本次模型/Schema/短 JD 可用；不能证明该供应商 strict 功能对任意 Schema 有形式保证。根因范围定位到“同一约束内联后成功、嵌套引用下失败”，没有服务端证据说明其内部缺陷。事实正确性仍需独立评测。

## 成本边界

累计 8 次生成请求（首轮 5 次、等价内联验证 3 次），无自动重试。先按请求 UTF-8 字节上界、协议余量和最大输出预留费用；采用当日官方高峰价（每百万输入缓存未命中 2 元、输出 8 元），再以 5 倍预留。所有调用预留不释放，累计 0.708220 元，低于 3 元；调用计数及金额跨进程保存在忽略的 .local/deepseek-s0-budget.json，超限不发送。

7 个成功 HTTP 响应有 usage，总输入 2698 tokens、输出 919 tokens。忽略缓存折扣、按高峰价保守估算合计 0.012748 元；首个 HTTP 400 无 usage，费用未知，仍保留该次预留。未读取账户账单，不把估算当作实扣或把错误费用记为零。

## 证据与后续

详见 [DEEPSEEK_VALIDATION.md](../DEEPSEEK_VALIDATION.md)、results/deepseek-live.json、deepseek-inline-live.json 及离线证据回归。保留失败，不覆盖历史测试。Python 依赖未增加或改版本。

LLM 可用性缺口已在该适配器范围内补齐；主业务仍等待用户确认。2026-10-20 已解除此前数据库启动执行阻碍并完成完整本地回归：63 passed / 1 skipped；命名空间、正常重启、空库重复迁移探针通过。原始模型证据与预算台账哈希未变，没有新增付费调用；旧有结果另存历史目录。此补跑确认技术门禁，不扩大模型适配器的保证范围。

官方参考（2026-10-19 实际读取）：[价格与模型](https://api-docs.deepseek.com/zh-cn/quick_start/pricing)、[Chat API](https://api-docs.deepseek.com/api/create-chat-completion)、[Strict Tool Calls](https://api-docs.deepseek.com/guides/tool_calls/)、[JSON Output](https://api-docs.deepseek.com/guides/json_mode)。
