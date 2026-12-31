# ADR-0004：结构化输出的验证边界

日期：2026-10-19。初次状态：本地 schema/协议边界通过，真实 LLM 选型未决。后续用户选择 DeepSeek 后已完成真实补测，采用内联 strict 工具输出，详见 [ADR-0005](0005-deepseek-strict-inline-schema.md)；下文保留初次验证的历史边界。

采用 Pydantic 2.14.1 的 strict 模型、extra=forbid，输出岗位要求、原文引用、source_version 和 unknowns。FastAPI 0.146.0 的请求/响应适配已测试。模型层保持供应商适配接口；本次仅准备一个 OpenAI-compatible Chat Completions JSON Schema strict 请求探针，不把此兼容协议当作所有供应商能力保证。

依据 [OpenAI Docs：Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)，分别处理 schema、拒答和不完整输出。本地可执行测试拒绝缺字段、额外字段、类型/枚举错误、坏 JSON、refusal、length/filter 及缺内容；这些响应是显式测试夹具，不能算作真实 LLM 输出。

反例实测：捏造的“十年 LangGraph 经验”可通过 schema，原文存在性校验会拒绝；把真实“优先”错误标为“必须”，连原文存在性检查也发现不了，需要语义/业务评测。结构正确与事实正确分开验收。

未发现供应商 URL/密钥/模型配置，没有创建付费服务或使用当前助手会话的内部凭据。`CR_S0_ALLOW_LIVE_LLM=1` 和明确 endpoint/key/model 是探针运行条件，不会自动设置。单次请求无自动重试、30 秒超时、600 输出 token 上限，输入固定合成 JD。费用未知时不记成零；真实供应商的 strict schema 支持、中文正确率、拒答/截断表现、长上下文、模型 revision 和费用仍未验证。

在获得具体处理方、模型和预算后，先补跑真实供应商验证并记录原始脱敏结果；未通过不能进入主业务。不会为了让测试变绿而改成普通 JSON 提示词或伪造响应。
