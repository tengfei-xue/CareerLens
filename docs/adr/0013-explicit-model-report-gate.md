# ADR-0013：显式单次生成报告与证据门禁

2026-10-22，采用；S3-MODEL-REPORT-01 R1 本地实现与限定回归完成，真实报告 Schema 尚未付费实测。

## 决定

正式 core 新增独立 ReportGenerator/ReportTransport 协议及 DeepSeekReportGenerator，不接入现有 graph/workflow，不改图版本、计划确认、migration 或默认 deterministic-copy-v1 行为。必须显式构造配置、预算及适配器才可调用；模块导入不读取环境密钥、不发网络请求。不从 S0 继承预算或执行真实付费调用。

沿用 ADR-0005 的 beta/chat/completions、deepseek-flash、thinking disabled、显式 max_tokens、单 strict 数据工具和内联 Schema；不使用 json_object、字段改名、自动修复或回退。工具无实现，模型返回值永不执行。历史 Schema 的成功不能证明新报告 Schema 的供应商兼容性或事实质量。

请求只包含目标、e1…e20 服务端局部证据 ID 和文本，不发送 workspace、对象位置或原来源 ID。调用方必须提供已授权引用及真实 read_evidence 回调；发送前回读全部输入，返回后再次回读所有被引用项。输出只能映射到原引用集合，quote 必须逐字等于完整 chunk 正文；不通过模型给的 URL/ID 去读对象，不改变 SourceVersion/chunk/locator。未知 ID、错误引文或回读失败均拒绝。

extract 必须只有一个引用、正文与完整引文完全相等，才沿用 fact/verified 的“逐字复制”语义。synthesis 为 fact/unverified、inference 为 inference/unverified；引用存在不能证明语义支持。unknown 无引文且状态 unknown；空证据只能返回空 claims 和明确 unknowns。模型不能自行指定 verified。ReportDraft 的 body/claims/citations 来自同一服务端映射，继续交既有 fencing/persistence 接口，不开旁路。

## 限额与恢复边界

输入目标最多4000字符，证据最多20条、每条16000 UTF-8字节、合计默认48000字节（硬上限64000）；完整请求默认65536字节（硬上限131072）。输出默认2048 tokens（硬上限4096）、响应默认131072字节（硬上限262144），claims及unknowns各最多20项。每次必须显式提供 GenerationBudget：最多1请求、完整输入字节和输出token上限，超限发送前拒绝。这是应用单次配额，不是供应商实际token/费用或可恢复账本，不宣称按字节准确估算账单。

适配器实例在发送前消费单次锁存，包含失败；无隐藏重试、重定向或第二次修复。错误只暴露稳定code及 not_sent/unknown/rejected：发送后断连/超时可能已经计费或成功，禁止据此自动重放。被拒绝的响应也不等于零费用。后续接入可恢复图之前，必须独立设计持久 STARTED/UNKNOWN、操作键、费用预留及 checkpoint 边界；本次进程内锁存不提供跨实例或崩溃安全。

HTTP transport 已实现，使用正式 core 直接依赖 httpx==0.28.1（锁文件仅增加core直接依赖关系，未升级已有包）。显式构造时加载平台CA根证书，不联网或读取key；每次请求复用验证上下文。异步总超时默认30秒、硬上限60秒，覆盖DNS/连接/发送/响应读取；连接默认5秒、读写默认10秒分别受总截止限制。同步本地配置/CA加载和证据回读不计入网络截止，不能把它称为整个业务函数的硬时限。

transport endpoint固定为DeepSeek beta；只有显式allow_network=true且显式传入SecretStr key才发请求，不读环境变量或历史预算。禁用环境代理/证书环境覆盖、HTTP重定向、HTTP transport重试；只接受200 application/json和identity编码，Content-Length及实际流均限额，错误响应正文不读取。网络断连/超时及5xx标unknown，其他HTTP或结构拒绝标rejected；两者均可能已计费，不自动重发。外部async取消保持取消传播及实例已消费，远端结果也须按未知处理。
