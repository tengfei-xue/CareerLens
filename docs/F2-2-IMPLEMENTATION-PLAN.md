# F2-2 Minimum Runnable Single Job Diagnostic Vertical Slice

日期：2026-11-12。目标是把 F2-0 `f2-0-single-job-diagnostic-v1` 语义落实为一条可由受控 CLI 触发的真实纵向路径，不扩大为 Career Platform。

## Goal

给定一份原始 JD 和一组用户明确提交的 Personal Facts，系统必须完成：

```text
raw input -> frozen snapshot -> deterministic requirement extraction
-> draft/reviewed/confirmed review -> conservative evidence matching
-> diagnostic + evidence-grounded actions -> contract validation
-> immutable PostgreSQL persistence -> readback
```

验收证明来自原始 JD/facts 输入和真实执行模块。验收代码不得构造中间 `Requirement`、`Assessment` 或 `DiagnosticReport` 代替产品路径。

## Implementation plan

1. **Execution contract and safety**：在现有 `cr_core.diagnostic` 之上实现确定性 extraction、review state machine、matching、diagnostic/action generation。输入文本只作为数据；词法无法证明的语义进入 `ambiguous`、`unclear_user_claim` 或 Unknown。
2. **Persistence boundary**：新增独立 `cr_diagnostic` Alembic schema 和 immutable records。复用 PostgreSQL、`WorkspaceContext`、RLS/租户会话模式；不复用旧 `research_tasks` / `research-report-v1`，因此不改变旧研究流程。
3. **Controlled entry**：新增 `python -m cr_core.diagnostic.cli`，从 JSON 文件读取原始 JD/facts，入口内部完成 snapshot、extraction、review、confirmation、execution、validation、persist、readback。没有 `confirmed` 输入字段，确认由服务状态转换产生。
4. **Tests and acceptance**：先用无数据库的真实执行模块覆盖 A-D/F，再用专用 PostgreSQL fixture 覆盖完整持久化和 E。测试只提供 raw input；中间对象由执行模块产生。

## Persistence strategy

`cr_diagnostic` 与主库同处一个 PostgreSQL database，但使用独立 Alembic version table，沿用现有 Memory migration 的模式。第一版记录四类对象：

- `input_snapshots`：每次 submit 的 immutable `InputSnapshot` JSON、摘要、workspace/actor。
- `requirement_reviews`：同一 snapshot 的 revision、生命周期状态、review JSON、review digest；revision 变更产生新记录，旧确认不会被覆盖。
- `diagnostic_results`：只允许引用 confirmed review，保存完整 `DiagnosticReport` JSON；数据库触发器禁止 update/delete。
- `diagnostic_events`：append-only 的 `draft`、`reviewed`、`confirmed`、`executed` 事件，便于证明真实状态转换。

所有读取和写入通过 `workspace_session`，因此 CLI 身份来自受控环境变量而不是用户输入。Input 或 review 改变时，confirmed digest 不再匹配；执行服务拒绝过期确认。旧结果仍绑定旧 snapshot/review。

## Review state machine

```text
submit -> draft -> reviewed -> confirmed -> execute
                         ^          |
                         +-- edit --+ (new revision; old confirmation invalid)
```

`reviewed` 表示候选 Requirement 已经由 review service 记录为可供确认的 revision；`confirmed` 只由 `confirm_review` 在同一 snapshot、同一 revision 和当前 review digest 下写入。输入 snapshot 改变必须重新 extraction，不能沿用旧 revision。诊断执行只接受状态为 confirmed 且 digest 精确匹配的 review。

## Model / deterministic boundary

F2-2 默认不调用外部模型。抽取器只识别有限、可审计的 JD 行和常见要求词，并保留每项原文 span；无法安全归类时 `extraction_status=ambiguous`、`category=other`、`priority=unspecified`，而不是猜测。匹配器只根据同一事实中的明确词项、学习/阅读限定词和证据状态分类：学习或接触永远不升级为实践；缺少事实生成 `no_relevant_fact` + `absent`；深度不清生成 `unclear_user_claim` + `insufficient`。

这是一条最小可解释执行器，不宣称通用自然语言理解。后续接入模型必须新增授权、结构化输出和语义质量门禁，不能静默替换此边界。

## Failure and Unknown boundary

- 非法输入、跨快照引用、坏 digest、未确认或 stale review：拒绝执行并保持既有记录。
- 无法安全抽取任何 requirement：review 可为 `blocked`，不会产生伪诊断。
- 抽取有限但存在完整可评估集合：按 coverage 产生 `partial`；Unknown、evidence gap、learning-only、conflict 本身不会改变 outcome。
- 所有 accepted requirements 都被真实评估且抽取完整时，即使 actions 为 `[]` 也可以 `complete`。
- Action 必须引用 target requirement 的 JD evidence 或 matched personal evidence；没有证据的泛化建议不生成。

## End-to-end acceptance

| Case | Raw input | Expected proof |
| --- | --- | --- |
| A | 明确实践陈述 | matching 产生 `direct_practice_claim`，可追溯 fact evidence |
| B | 阅读/学习/接触 | `learning_or_exposure_only`，不升级实践 |
| C | 不提供相关事实 | `no_relevant_fact` + `evidence_gap`，不写“不会” |
| D | 无法安全分类的 JD 项 | `requirement_ambiguous`，保留原文和 Unknown |
| E | 改 input 或 review 后执行旧确认 | 明确拒绝 stale confirmation |
| F | 所有要求均有充分实践材料 | `complete` 且 `actions=[]` 合法 |

最终 V4 证据必须包含：受控入口命令、原始输入、生成的 requirement/review/assessment/report、数据库记录和 readback；不能以 Pydantic round-trip 或手工 fixture 作为纵向证明。

## Explicit exclusions

本 Slice 不做前端页面或视觉设计、多岗位比较、简历解析、自动岗位抓取、外部模型供应商、新队列/向量库/对象存储、长期行动追踪、自动投递、自动 Memory 写入、匹配分数、录用预测，以及将新结果写入旧 `research-report-v1`。
