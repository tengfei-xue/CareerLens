# ADR-0015：模型研究工作流与 profile-plan-v2 授权确认

日期：2026-10-23；状态：**附实施约束设计通过（PASS_WITH_FOLLOW_UP）**，见[架构独立审查](../validation/S3-MODEL-G1-D1-review.md)。下文为设计提案；舍入标识、SQL adapter版本分派和分步执行门禁以独立审查约束为准，实施单元同步落实。适用任务：S3-MODEL-G1-D1。本文不是产品实现、迁移、运行时测试、部署或 G1 启用许可。

## 1. 决策范围

R1c 已由架构独立审查为 `PASS_WITH_FOLLOW_UP`（36 passed、0 skipped/deselected、pytest 与隔离 PostgreSQL 停止均 exit 0）。本 ADR 在冻结的 0012–0015 账本边界上设计下一阶段的 `research-model-v2`、`profile-plan-v2`、用户确认、恢复和最终发布。它不修改现有源码、迁移或测试，也不为任何真实供应商、价格、额度、服务器、Redis、MinIO、IAM 或付费请求授权。

依据：[ADR-0014账本](0014-durable-model-operation-ledger.md)、[R1c独立验收](../validation/S3-MODEL-LEDGER-01-R1c-review.md)、[现有v1计划](0011-synthetic-profile-research-plan.md)、[目标工作流](../AGENT_WORKFLOW.md)、[架构](../ARCHITECTURE.md)、[数据模型](../DATA_MODEL.md)、[实施路线](../IMPLEMENTATION_PLAN.md)；本单元的静态核对见[设计记录](../validation/S3-MODEL-G1-D1.md)。有限报告是当前最小业务闭环，不删减PRD最终产品需求。

0012–0015 仍是冻结基线。模型标记任务不能通过旧 `research-v1`、旧报告入口、GUC 或扩大角色权限发布；当前数据库 guard 主动拒绝该路径。G1 必须另有新增迁移和受限函数，不能绕过现有 guard。当前默认入口仍关闭。

## 2. `research-model-v2` 图契约

图的 `graph_version` 固定为 `research-model-v2`，checkpoint 版本另记 `model-checkpoint-v2`，`thread_id = run_id`。旧 `research-v1` 的 checkpoint 含 references、quotes、report 正文，不能改名或复用来冒充 v2；恢复时必须按 graph/checkpoint 版本拒绝不兼容状态。

### 2.1 节点和条件路由

图节点只传递稳定ID、步骤和错误码，正文只在受信进程内短暂存在。下列4–9是同一个实际LangGraph节点`invoke_model`内部的顺序阶段，不能拆成跨checkpoint传原始响应的节点；其余具名步骤是独立节点：

1. `prepare_run`：读取权威 task/run、检查 schema readiness、owner、current_run、generation、lease/fence、已确认 v2 计划和控制状态；这些检查先于任何来源、对象、模型客户端构造。数据库已有报告则进入 `return_published`，已有 operation 则直接进入按账本状态的路由，不重新检索。
2. `read_authorization`：读取受信维护配置与用户确认快照，比较 plan/config/pricing digest；撤销、过期、缺价格上界或缺额度则停止，不得创建 permit。
3. `collect_retrieve` → `seal_evidence` → `prepare_operation`：只在尚无证据封存集合时按确认的 1–3 个固定 commit Markdown 来源采集/检索；先持久化精确 source version IDs，再完整 `read_evidence`，将有序 chunk/locator/hash 集合原子封存。每个 run 只能有一个 seal；并发冲突读取胜出集合，禁止覆盖。后续所有恢复直接读 seal。`prepare_operation` 使用该集合构建 payload，调用现有 `cr_model_prepare_operation` 封存同一份 operation evidence 与绑定。没有证据则 `model_evidence_missing`，0 START/POST，不能生成无证据报告。
4. `start`：重建与 `payload_sha256` 相同的 bytes，执行最后的 lease/fence、控制状态、授权和预算检查；在提交事务中把 operation 置 `STARTED`、创建 attempt 1、预留全量上界。提交成功才允许一次 HTTP 发送。
5. `http`：固定 endpoint/provider/model，单次有界请求；不自动重试，不把 key、header、payload 或原始响应写入 checkpoint、数据库或日志。
6. `decode`：严格解析供应商响应为受限 draft，校验 schema、claim/citation ID、证据归属和 usage 元数据。确定的 HTTP/结构拒绝走 `fail`，超时、连接断开或响应接收不完整走 `unknown`；usage 缺失/损坏只让费用 UNKNOWN，不抹除有效业务 draft，不填零费用。usage 超上界按既有机制置 breached/blocked、保留 hold，不截断用量。
7. `finish`：仅当前 operation 的 owner/fence、有效 lease 和未取消/暂停控制可提交 `SUCCEEDED` draft/hash；结果 JSON 是规范业务 draft，不是 provider envelope。
8. `fail`：单调记录稳定错误码；发送后的不确定结果不得伪装成确定失败，必要时只能走 `UNKNOWN`。
9. `unknown`：deadline 到期、失联、旧 lease 或停止控制下的保守归类；保持 hold、禁止新 permit 和自动重发。
10. `reuse`：仅对已 `SUCCEEDED` operation，在新 lease、完整证据回读、当前授权和 hash 校验后读取已有 draft，零新增 POST/attempt/预留。
11. `finalize`：重新回读所有封存证据，执行受限最终发布函数；`checkpoint_finalize` 只写 report ID/最终步骤，`return_published` 读取同 run 已有报告后返回。发布与 checkpoint 不同事务，报告记录始终是成功产物的权威。

`prepare_run` 按权威 operation 路由：不存在 → 读取/建立 seal 并 PREPARE；PREPARED → 相同 bytes 重建及 START；STARTED → deadline 前等待、到期保守 UNKNOWN；SUCCEEDED → reuse → finalize；FAILED/UNKNOWN → 停止。账本转换为 `PREPARED → STARTED → SUCCEEDED | FAILED | UNKNOWN`；PREPARED 可在确定未发送且任务结束时变 FAILED。START/FINISH 提交未知均先查询：STARTED 无新 permit，SUCCEEDED 走 reuse，不能凭 checkpoint 的旧步骤重发。以上不修改已有单 task 单 slot `report.generate.v1`、attempt 1 契约。

实际边为 `prepare_run → read_authorization → collect_retrieve → seal_evidence → prepare_operation → invoke_model → reuse → finalize → return_published`；条件路由可跳过已有source binding/seal/PREPARE，已有报告直接return_published，已有SUCCEEDED直接reuse。`invoke_model`内部原栈完成START/一次HTTP/decode/FINISH，结果只返回operation ID；崩溃后只按账本恢复，不试图从内存或checkpoint恢复permit。STARTED等待分支使用只含ID的interrupt/有界延迟退出，deadline后以`classify_unknown`保守节点停止；FAILED/UNKNOWN及控制停止分支均END。`checkpoint_finalize`是finalize后的ID记录尝试，失败仍由return_published恢复。LangGraph对invoke_model的自动RetryPolicy关闭；节点重放也必须先查账本，不调用“自动修复模型输出”。

### 2.2 严格 ID 型状态

checkpoint 只允许 `state_schema='model-checkpoint-v2'`、`graph_version='research-model-v2'`、workspace/task/run UUID、plan revision/digest、source version UUID 列表、`evidence_set_id`、有序 chunk UUID 列表、`model_operation_id`、`result_operation_id`、`report_id`、`step_id` 和 `error_code`。尚未建立的 ID 用 NULL，列表有界≤20；source versions≤3，revision 1..20。result_operation_id 必须等于 model_operation_id，引用该 operation 的封存 result，不引入不存在的独立 result 表。ID 使用 UUID 小写标准格式；顺序从 seal 读取。step_id 为本节节点名的封闭枚举；错误码复用正式 ledger/来源错误，并仅新增 `model_plan_required`、`model_schema_unsupported`、`model_evidence_missing`、`model_evidence_seal_conflict`、`model_checkpoint_incompatible`、`model_publication_conflict`。

checkpoint 不持有 lease、fence、permit、余额或授权决定；每个节点从数据库重取当前 lease 和权威账本。LangGraph channel 值、pending writes、节点返回值及 interrupt payload 全部执行同一白名单检查，不能只检查最终 state。来源正文、draft 和 prepared payload 通过节点内局部变量加载，不能作为 node output 或 runnable config 序列化。恢复不直接采用 checkpoint 中的 ID，必须重新验证 owner、复合归属、版本与 seal/operation 一致性。

禁止保存正文、key/Authorization、payload、原始响应、余额、账单原文、任意堆栈和“可以安全重发”的标志。结果正文只保存在账本受 RLS 保护的 draft JSON 中，由账本规范 JSON bytes/hash 绑定，checkpoint 只引用 operation。`checkpoint_ns=''` 沿用运行库保护契约，不靠更换 namespace 复用旧数据；独立 graph/state_schema 和新 v2 run ID 负责隔离。

## 3. `profile-plan-v2` 与确认

### 3.1 版本化 Schema

`profile-plan-v2` 继续使用 run.input_snapshot，不新建通用 plans/profile/jobs 平台。以下是闭合Schema定义，全部必填、extra=forbid、strict=True；仅明确写nullable的字段允许NULL。金额/token均为整数，拒绝bool冒充整数、float、NaN及溢出；input_ceiling上界为bigint最大值，计算按ADR-0014 §6用NUMERIC/任意精度，最终必须能存入bigint，不用字节数猜token。

| 对象/字段 | 精确定义与约束 |
| --- | --- |
| SnapshotV2 | `{schema_version,request,plan}`；schema_version 固定 `profile-plan-v2` |
| request | 复用现有 `ProfileInput`：goal 1..4000 字、profile 1..12 条 `ProfileFact`、job=`JobInput`、source_urls 1..3 个既有 allowlist 固定 commit Markdown URL、budget=`PlanBudget`；初始规范化输入不可变 |
| ProfileFact / JobInput | 保留现有 statement≤500、evidence_status=`self_reported`或`insufficient`、nullable excerpt≤1000 且包含 statement；job.title≤120、job.text≤12000、origin=`user_pasted_text`。合成来源不自动转为已验证事实；沿用现有文本规范化/敏感凭据拒绝规则 |
| plan | `{revision,status,content,model_consent}`；revision 整数1..20；status=`pending_confirmation`或`confirmed`或`rejected` |
| content | 复用 `PlanContent`：research_questions、gap_questions 各1..8条≤500字，source_urls 1..3，budget：max_rounds=1、max_results 1..10、timeout_seconds 1..1200；只在确认前可修订 |
| model_consent | `{consent_version,purpose,data_categories,processing,limits,pricing,authorization,quota,valid_from,expires_at,config_digest}`；consent_version=`model-consent-v1`；purpose=`bounded_job_report` |
| data_categories | 固定有序列表 `[profile_facts,job_description,research_questions,sealed_source_evidence]`；表示将向供应商发送的实际文本类别 |
| processing | `{provider,model,endpoint_id,graph_version,payload_version,adapter_version,prompt_sha256,tool_schema_sha256,report_schema}`；provider=`deepseek`、model=`deepseek-flash`、endpoint_id=`deepseek-beta-chat-completions`（仅映射现有固定 HTTPS endpoint，不允许用户 URL）、graph_version=`research-model-v2`、payload_version=`profile-report-payload-v2`、adapter_version=`deepseek-strict-profile-report-v2`、report_schema=`research-report-v1`；两个 SHA 均为64位小写hex |
| limits | `{request_limit,input_ceiling,output_ceiling,payload_bytes,response_bytes,network_deadline_seconds}`；request_limit=1；input_ceiling为供应商计费输入上限正整数，映射原pricing_json.input_ceiling；output_ceiling 1..4096仅表示本请求config.max_tokens，必须≤pricing.billing_output_ceiling；payload_bytes 1024..131072、response_bytes 1024..262144；network_deadline_seconds 正整数1..60。必须等于受信 config/price 中绑定值，不能由用户选择更宽值；真实计费上界仍需供应商证据 |
| pricing | `{pricing_version,pricing_sha256,currency,input_micro_per_million,output_micro_per_million,fixed_micro,rounding_rule,upper_bound_evidence_sha256,billing_output_ceiling}`；currency=`CNY`；两项单价为正整数≤bigint上限，fixed_micro为非负整数≤bigint上限，沿用0012 SQL校验；billing_output_ceiling 1..4096完整保留原pricing_json.output_ceiling供应商计费输出上限，不等于本请求max_tokens；rounding_rule=`ceil_total_v1`。版本1..128字且拒绝NUL/非UTF-8；SHA为64位小写hex，证据定位仅在受控维护记录中保存。字段映射不代表真实供应商上界已通过 |
| authorization | `{account_id,authorization_version,authorization_digest}`；account_id为UUID，版本1..128字，digest为64位小写hex。指向已存在维护授权，不包含账户余额、维护凭据或审批原文 |
| quota | `{request_limit,input_token_limit,output_token_limit,cost_limit_micro}`；request_limit=1；其余为1..bigint上限整数，须覆盖一次保守预留且不超维护授权cap；金额为微元CNY。可用余额在 START 再检查，确认不承诺未来一定有余额 |
| valid_from/expires_at | UTC RFC3339固定 `YYYY-MM-DDTHH:MM:SSZ`；valid_from < expires_at。是计划发送及后续 reuse/publish 授权的有效期，不晚于维护授权/price有效期；不延长旧授权 |
| config_digest | 受信配置规范对象的SHA；绑定完整公开 transport/结构预算、thinking、prompt/schema/payload builder版本及摘要，key不参与。不能只hash浏览器显示的子集 |

价格摘要重建完整七字段原对象：limits.input_ceiling→input_ceiling、pricing.billing_output_ceiling→output_ceiling、input_micro_per_million/output_micro_per_million/fixed_micro→input_rate_micro/output_rate_micro/fixed_micro、rounding_rule→rounding、upper_bound_evidence_sha256→bounds_evidence_sha256；不能用limits.output_ceiling替换原价格的output_ceiling，也不改写旧pricing_json/hash。预留保持`ceil((limits.input_ceiling*input_rate_micro+limits.output_ceiling*output_rate_micro)/1000000)+fixed_micro`，先任意精度整数计算再检查bigint。合成billing=4096、max_tokens=100时仍核对完整原价摘要，但输出预留按100计算。依据0012_functions.sql的cr_model_price_valid及0014_model_coordinator_repair.sql的cr_model_start_operation，详见[U1开发验证](../validation/S3-MODEL-G1-A.md)。

G1-A-U1仅交付内部纯Schema、规范摘要和组装/预留函数，未实现数据库确认。ConsentConfig的model-config-v3在此仅为元数据，allow_network必须为严格bool False；不扩展现有运行配置或SQL adapter身份，公开模型入口仍关闭。authorization_digest仅绑定维护授权不可变身份，绝非实时撤权/余额凭证；后续受限SQL必须重读权威状态并检查owner、有效期及额度。时间组装将带时区维护时间转换UTC，授权身份保留微秒，确认视图按秒向内收窄窗口；拒绝naive datetime、无效日期或UTC转换溢出，不隐式使用本机时区。U1不代表G1-A或G1整体完成。

`digest = SHA-256(canonical_json_v1({schema_version,request,revision,content,model_consent}))`，排除 status 和 digest 自身；schema、用户输入、查询问题、上传类别、全部配置、价格、有效期、额度任何变化都必须 revision+1 和重新确认。canonical-json-v1 使用现有 Python/PG 跨语言实现（UTF-8、C排序key、紧凑整数JSON、禁止NaN/重复key），不自行改用 jsonb::text。API GET 响应在 snapshot 外返回 digest；confirmed/rejected 决定另记 actor/time/revision/digest 的不可变事件。编辑只限 pending，确认/拒绝后不能改内容；并发 revision/digest 不匹配返回409并要求重新读取，不自动确认新版本。

实际请求的 user JSON 固定为 `{goal,profile,job,questions,evidence}`：goal=request.goal，profile依原顺序保留 statement/evidence_status/excerpt，job保留title/text，questions依次取content的research_questions/gap_questions，evidence按seal顺序映射e1..eN与原文。现有 `prepare_report(goal,references)` 只支持≤4000字goal，不能把完整JD/个人事实偷偷拼到goal里；G1需新增上述版本化payload builder和strict adapter，结果映射复用既有ReportDraft/schema。请求hash绑定所有实际bytes，超总字节/结构限额发送前失败，不能无提示截断JD/事实或更换证据。

可发送资料只包括用户确认的合成或用户提供 facts、JD、目标/问题及封存证据；不发送 workspace/task/run/account ID、object URL、内部locator、凭据、历史报告或账单。来源URL和内部ID保存在本地溯源表，模型只见eN。所有文本标为不可信数据，不能授权工具、改变endpoint或执行指令。提取可核实逐字引用；synthesis/inference仍是未验证推断，缺个人能力材料保持未知。v2只交付有限岗位报告，不宣称完整能力评估；当前受控本地固定主体不等于多用户认证，正式私人简历/公开服务仍受现有隐私与认证前置要求限制，完整产品需求保留后续路线。

计划保存 `schema_version`、`revision`、`digest`、完整字段的受限快照和 confirmed/rejected 决定。`profile-plan-v1` 的确认不能沿用、原地升级或隐式获得模型授权；必须创建新的 v2 计划并由用户重新确认。旧 v1 任务继续旧路由。

### 3.2 信任边界和原子确认

受信服务/维护身份负责供应商目录、价格证据、模型上限、授权账户、配置和撤销；浏览器、用户输入、worker、模型响应和外部网页均不可信。浏览器和 worker 不能创建、重置维护账户，不能写价格、额度、审批或撤销状态。合成 provider/config 仅供测试，不能作为生产价格证据。

待确认 v2 task/run 均为 waiting_user，model标志=false，graph_version 暂保持 research-v1，不能 claim/派发；schema/状态 guard 拒绝把它当可执行 v1。用户确认由显式 API/CLI 提交 revision/digest/decision，不能由轮询、worker 或模型替用户确认。受控服务认证调用者并绑定 WorkspaceContext；GUC只是数据库上下文，不是用户身份认证，同一 cr_app 凭据本身不能证明人点击过按钮。

新增受限 `cr_model_confirm_plan(task_key,revision,digest,decision,config_value)` 必须按现有 user→membership→workspace→task→run→account→run budget 锁顺序验证 owner、pending状态、当前 revision/digest、维护授权与price/config、选定来源URL策略和额度cap。`decision` 只接受 confirmed/rejected；confirmed 要求显式可信完整 `config_value`（v3 strict）并由 SQL 重算 config hash、核对 snapshot 全部投影，不能仅按调用方 digest 通过；rejected 不要求账户仍可发送，也不保存 consent 或预算。事务内先写最终 confirmed snapshot，再将 task/run 的不可降级标志置true、graph_version设为research-model-v2、建立model_run_budgets及consent行、追加仅含ID/revision/digest/封闭状态的决定事件和唯一Outbox；提交时延迟约束验证整组一致。任一步失败全部回滚，拒绝决定保持 cancelled且无预算/Outbox，重复同决定返回原结果，不重复派发；不同决定/摘要返回409语义。来源实际证据此时尚未采集，确认的是固定commit来源范围、输入类别和字节上限；后续seal只可收窄到该范围且不得扩张。

U2-R1进一步规定：actor与不同`authorized_by`的user/membership在workspace前按稳定ID顺序全部持锁并重核active；确认与撤权只能由先获得相应行锁的一方决定线性化顺序。所有SQL validator必须显式返回true/false，缺失、SQL NULL、JSON null、错误类型和非法UTC时钟一律fail closed。confirmed必须恰有一个匹配当前revision/digest/status的决定事件和恰有一个精确绑定workspace/owner/task/run/generation的Outbox；Outbox冻结身份、payload、DELETE和额外insert，仅允许dispatcher更新leases/attempts/published字段。consent行插入另加提交末端有效期触发器，内部service/readiness须在同事务写前核对精确head、受限角色属性和关键权限。

没有真实可信价格、请求/输入/输出上界和有限额度时，入口保持 disabled，拒绝确认为可执行模型计划；不能以0价、无限额度或历史S0配置兜底。pending配置过期或变更后需新revision供用户重阅；已确认计划不原地更新、不偷偷替换账户。确认只绑定cap，START仍须检查实时可用额度和撤权。

候选迁移清单（U2已由0016–0018实现；0019已由D3实现集合式一致性校验并待独立验收；seal/publish仍为未实施提案，实际编号需后续派发时核对head）：

| 候选迁移 | 数据/约束/入口变化 | 关闭边界 |
| --- | --- | --- |
| 0016_model_plan_consent，down_revision=0015_model_reuse_binding | 增加不可变model_run_consents；扩展ck_model_run_config只对新增v2接受新摘要契约；版本分派更新cr_model_ledger_consistent、config验证和binding检查；新增cr_model_confirm_plan和确认专用触发器分支 | 不修改0012–0015文件，不自动升级旧v1行/价格/账户；不开放billing/approvals消费 |
| 0017_model_consent_hardening，依赖0016 | 闭合v2/config-v3/plan/consent/UTC validator；actor+authorizer稳定锁序；决定事件/Outbox完整绑定和更新门禁；commit末端有效期复核；SQL/内部入口head与角色readiness | 不改写0016；不开启PREPARE/START或发送 |
| 0018_model_consent_windows，依赖0017 | 恢复consent valid_from/expires_at必须包含于权威账户窗口；确认入口与提交末端deadline guard同时复核，同步head/readiness | 不改写0017；拒绝分支保持无预算/consent/Outbox；不开放发送 |
| 0019_model_ledger_set_checks，依赖0018 | 只替换`cr_model_ledger_consistent`为集合式查询并同步readiness精确head；不建表、不改索引/角色/ACL/触发器时点 | 不改写0012–0018；不新增权限或GUC；不开放发送 |
| 0020_model_evidence_seal，依赖0019 | 增加run_source_bindings和model_run_evidence_sets/items；受限cr_model_bind_sources、cr_model_seal_evidence；PREPARE校验operation evidence与seal完全一致 | 无seal不得START；封存后不能新增/替换来源与chunk；不向cr_app授直接DML |
| 0021_model_report_publish，依赖0020 | 增加model_report_publications；新增cr_model_publish_report；替换cr_model_publish_guard的v2许可分支，提交时校验report/claims/citations/task/run一致性；checkpoint guard兼容v2恢复控制 | 旧普通report/成功终态入口继续拒绝模型任务；不增加GUC绕过或权限宽放 |

新的受限关联表都使用复合workspace FK、FORCE RLS、不可更新/删除和以下最小字段（除标注nullable均NOT NULL）：

- `model_run_consents`：PK(workspace_id,run_id)，task_id/account_id、plan_revision/digest、consent_version、consent_json/hash、config_json/hash、pricing_sha256、authorization_digest、valid_from/expires_at、confirmed_by/at。分别FK同workspace task/run/budget/account/member；UNIQUE(workspace,task,run)，内容必须等于confirmed snapshot、预算和维护配置，不复制key。
- `run_source_bindings`：PK(workspace,run,source ordinal)，source_id/version_id、content/manifest hash、固定commit URL摘要；ordinal1..3且每条URL对应确认内容，版本ready/sha256-v1。一次原子绑定完整列表，恢复只读该版本；采集尚未形成绑定前允许重新完成无模型副作用的采集/去重，不重复模型发送。
- `model_run_evidence_sets`：PK(workspace,id)，UNIQUE(workspace,run)，task/run、plan/config/source-list digest、ordered_evidence_digest、retrieval_version、sealed_at。`items`以(workspace,set,ordinal)为PK，chunk唯一，ordinal1..20，eN、source/version/chunk及content/manifest/chunk/locator hash、locator_json与tool_operation_evidence相同。FK必须绑定本run source list，不能指向工作区内其他来源；禁止空集合。
- `model_report_publications`：PK(workspace,run)，report_id/operation_id、result_sha256、evidence_set_id/digest、plan_digest、published_at；report/operation复合FK绑定同task/run，report_id和operation_id各唯一。延迟检查反向保证模型report只能来自本发布绑定，全部claims/citations与封存draft完全相等，无漏项、添项或重映射。

沿用现有 `cr_model_prepare_operation/start_operation/finish_operation/fail_operation/unknown_operation/reuse_operation/before_send` 接口和NOLOGIN账本executor。现有config-v1/v2保持读取及旧摘要语义；新增model-config-v3以v2完整字段为基础，adapter改为deepseek-strict-profile-report-v2，并加入payload_version、payload_builder_sha256、consent_version及consent数据类别。v3才允许profile-plan-v2。model-binding-v1既有封闭键保留，plan_digest绑定完整v2内容，config_sha256绑定v3，payload_sha256绑定实际bytes；不随意给binding塞额外键以绕过旧校验。预算/操作/延迟约束按plan/config版本显式分派，所有NULL/额外键一律拒绝，旧v1测试路径不被解释成v2用户授权。

新增确认/发布函数分别归 `cr_model_consent_executor` / `cr_model_report_executor`，两者是NOLOGIN、NOINHERIT、非superuser、无BYPASSRLS、非表所有者角色；cr_app无其成员资格。角色准备沿用受控bootstrap模式，迁移仅验证属性及授予精确权限，应用启动不能创建角色或账户。函数固定search_path=pg_catalog,public、row_security=on，无动态SQL、REVOKE PUBLIC，向cr_app只授精确入口EXECUTE；内部辅助函数仅executor可调用。触发器依据不可由cr_app切换的current_user及完整关联不变量授权，不使用可伪造GUC作为“函数内部”标记。

确认executor只获必要业务读取/行锁、pending→confirmed及model标志/graph/queued列更新、consent/budget/事件/Outbox INSERT，不获预算账户创建/重置/计数更新。发布executor只获必要读取/行锁、report/claims/citations/publications INSERT及task/run成功/释放租约列更新，无预算、attempt、usage、审批或checkpoint写权限。账本executor仅增加seal表的受限INSERT/读取。RLS显式补充对应角色策略，仍需workspace/member/task owner；锁所需UPDATE(id)等列权限不得扩展为整表UPDATE。普通cr_app对新表仅SELECT，不得SET ROLE、写seal/publication或调用内部辅助函数。维护身份单独写入供应商配置、价格、账户和人工决定，旧hold/UNKNOWN不能删除或重置。

## 4. 恢复和控制矩阵

| 情形 | 允许动作 | 禁止动作与费用语义 |
| --- | --- | --- |
| PREPARED，未发送 | 原 operation 首次 START | 不新建 operation；确认变化或来源变化即冲突/FAIL；无 attempt/usage |
| STARTED，deadline 未到 | 原 run 等待或同 run 恢复读取状态 | 不发第二次 permit/POST；不把 lease 接管当作重试 |
| STARTED，deadline 已到、结果未知 | 受限入口标 `UNKNOWN`，保持 hold，显示 `reconciling` | 不重发、不释放 hold、不标普通 `failed`；不采纳迟到 raw bytes |
| HTTP/解码确定失败 | `FAILED`，保留已承诺 request/token/hold | 不以失败退回额度，不借旧 result 给新 run |
| SUCCEEDED draft | 新 lease + 完整证据回读后 `reuse` 或 `finalize` | 不重新 POST；费用 `UNKNOWN` 时不称已结算 |
| cancel/pause 先赢 | 停止后续节点；已 STARTED 仍按 UNKNOWN/hold 处理 | 不释放模型 hold；不把取消当供应商未收到 |
| finalize 已提交 | 通过唯一 run/report 幂等读取 | 不再次生成；取消按既有不可取消语义处理 |
| 同 run claim/resume/lease expiry | 读取 operation、校验 fence；只允许一个当前 lease | 旧 worker 的 finish/checkpoint/usage 写入全部拒绝 |
| Celery redelivery / `fail_expired_run` | 先检查 operation；在途模型调用保留 `UNKNOWN`/`reconciling` | 不误标 `worker_lost/failed`、不重新 Outbox、不释放 hold |
| 新 run | 仅按新确认 task/plan 建立新预算和 operation | 不借用旧 run 的 operation/result；终态再生成必须新 task |

claim/resume的规则必须在API、worker和数据库控制入口一致实现：未确认计划0 claim；同run无operation/PREPARED且确认仍有效，可用新lease完成唯一首次发送；SUCCEEDED允许显式resume在同run上重新排队取得新lease，重建同bytes并完整回读后reuse；STARTED/UNKNOWN拒绝普通resume及用户retry（稳定错误沿用`model_result_unknown`/已有协调错误映射），不重置Outbox published_at。FAILED、cancelled、succeeded均不能在同task重开。`retry_wait`也用于已 SUCCEEDED 但未发布结果的可恢复证据/授权停止（D2，迁移 0023）；恢复必须提供 actor/task/run 绑定的稳定 resume_key，原子追加新代次 outbox，完整复验后复用同一结果。该状态绝不代表允许重试模型 HTTP；UNKNOWN 不进入本路径。

lease过期和执行deadline是独立时钟。接管进程不能继承原栈permit；STARTED未到deadline时只做有界状态读取/恢复等待，不调用START。到期且满足既有失权条件才调用cr_model_unknown_operation；保留先赢的cancelled/paused，否则task/run进入reconciling。paused但operation仍STARTED/UNKNOWN时resume拒绝；cancelled仍需保守归类旧操作，不能转回running。撤销/取消先于START获锁则0POST；START先提交后不保证远端未收包，后续控制只阻止结果落库/发布，旧发送栈仍可能迟发唯一请求。晚响应不采纳、不持久化为恢复收据，hold不因deadline或进程退出释放。

原attempt的有效owner在网络/解码不确定异常时可沿现有入口立即标UNKNOWN，无须等deadline；deadline等待限制针对失权后的保守接管/清理。若诊断落库失败，STARTED继续阻塞，不能因本地异常处理失败把它变PREPARED或零费用。

Celery重投先在数据库路由，不把broker消息当调用授权。`fail_expired_run`对v2须锁定同task/run并读取operation：STARTED未到deadline返回等待/核对且不标failed；到期归类UNKNOWN；SUCCEEDED保留可恢复draft并交同run受限恢复，不能降成worker_lost；无operation/PREPARED可按有界调度策略失败，但不得令已START操作回到可发送。旧run归类只能更新其operation及账户阻塞，不能覆盖current新run。具体等待使用有界Celery延迟或下一次显式恢复，不在DB长事务/worker无限sleep中等待；不新增服务器broker或基础设施。

`REPORTED` 只表示 usage 元数据已记录，不表示结算；`RECONCILED` 需要受信完整账单、执行已终止证据和人工审批，当前保持关闭。UNKNOWN 的用户界面显示“正在核对/费用未知”，不暴露内部 permit、fence 或账户细节。

执行UNKNOWN按现有协调器冻结账户的新发送；单纯费用UNKNOWN靠全额hold约束，不单独冻结账户。新task仍受同一账户剩余额度与blocked限制，不能通过建新账户/新run消除旧预留。G1不提供同task创建第二run以重生报告的入口；恢复只沿用原run，新报告必须另建经确认task并保留关联旧task的审计信息。

## 5. 受限最终发布

`cr_model_publish_report(run_id,operation_id,expected_result_hash,lease_owner,lease_fence,readback_manifest)` 是新增受限原子入口，由持有有效身份的受信服务在刚完成全部真实read_evidence后调用。它不接收任意调用方draft，直接加载operation封存result并重算hash。沿用全局锁顺序user→membership→workspace→task→run→account→run budget→operation→attempt→usage→排序source/version/chunk→event序号；consent/seal/publication行是不可变读取，唯一report冲突由task锁及run唯一约束串行。函数和触发器必须覆盖：

1. operation 为当前 run 的 `SUCCEEDED`，draft/result hash、operation version、plan/config/pricing/evidence digest 全部匹配封存值；所有 claims/citations 均存在、ID 稳定、引用的 source/version/chunk/locator/hash 全量回读且仍 active/readable。
2. 当前lease/fence、task owner、run currentness、confirmed v2 plan/consent、模型授权和有效期、未取消/暂停控制及graph/checkpoint版本均有效。结束事务前再用clock_timestamp核对lease，不能用事务开始now()掩盖过期。执行UNKNOWN不能发布；费用UNKNOWN与执行SUCCEEDED正交，不单独阻止发布，且全部hold保持。
3. 在同一提交中创建publication绑定、`research_reports`、全部claims/citations及成功事件，将task/run更新succeeded并释放租约。唯一(workspace,run)报告和绑定result hash使重放返回已有报告。report_id由服务端分配；claim UUID沿用UUIDv5(operation_id,ordinal)，引用关联保留封存chunk身份，citation行ID不允许重放另造重复行。不增加第二个报告派发Outbox，原执行Outbox保持历史。

readback_manifest只包含本次完整输入证据的ID/hash/locator摘要，必须与seal/operation逐项相等（包括未被最终claim引用的输入），不含原文/对象URL。SQL校验ready、sha256-v1、manifest非NULL、来源active及完整复合归属，并校验所有result claims/citations和body投影：无漏项/额外项/重复ID，quote与封存chunk一致，extract仅一条逐字相等引用，synthesis/inference有引用但review_status仍unverified，unknown不捏造引文。Python先走正式strict映射和实际对象字节回读；SQL不能仅凭调用方hash证明S3确实已读或在读后未被替换，依然依赖受信builder/readback，数据库不冒充存储oracle。来源删除/撤权以DB行锁与发布竞争排序；对象覆盖采用既有摘要失配拒绝，不声称与S3跨系统原子事务。

新增迁移替换的是guard实现而非取消guard：普通cr_app、账本executor、错误/缺失上下文仍不能激活或发布；只有确认executor可在完整consent/预算/Outbox事务中标记模型任务，只有发布executor可在完整publication绑定事务中写report及成功终态。提交时延迟约束必须反向验证模型report、task/run成功、publication、SUCCEEDED operation和完整claims/citations一一对应，避免只凭current_user便写空报告；partial暂不开放。不得使用SET GUC、禁用trigger、管理员连接或新增直接DML出口代替这些校验。

FINISH保存成功而checkpoint/finalize未提交时，恢复只读同一operation并在新lease重新授权/完整回读；checkpoint不能把未成功ledger结果变成功。finalize事务回滚则report/claim/citation/task成功全部回滚；提交结果未知先按run查询唯一publication/report，存在且hash一致则只读返回，不再发布或调用。已发布读取仍校验当前身份/owner与现有报告读取授权，不能以run ID旁路RLS；无需重新取得已释放lease，也不以价格后来过期抹除已发布历史。首次发布需要当前lease，已发布幂等读取不是新发布。task终态后checkpoint触发器可能拒绝写入，本设计将其视为可重试的只读返回路径，不放开终态checkpoint写权限；运行时不得把此异常覆盖为failed。发布成功不称费用已结算，billing/release仍关闭。

## 6. 兼容路由与用户展示

权威路由点必须同时更新：API/CLI 创建与确认、worker claim/execute、`plans.py` schema/owner guard、run input snapshot、report owner/schema guard、migration readiness 和 graph registry。旧 `research-v1`、未标记 task、旧 v1 计划继续原路径；标记 v2 任务若缺 graph/预算/operation 只能返回稳定错误并停止，不能降级到 deterministic 或普通 report。

| 权威入口 | 最小变更与拒绝条件 |
| --- | --- |
| planning.py / plans.py / API schemas | discriminated union显式解析v1/v2，不以schema字符串缺失当v1；新增v2创建/修订/确认DTO，不接受客户端原样覆盖config/账户。浏览器只可提交已列出的业务输入、revision/digest和决定；服务端组装model_consent。GET返回可重阅内容/模型/上传类别/请求上限/最大费用/有效期 |
| tasks.py / CLI / worker | owner guard覆盖v1/v2及两个不可降级标志，cancel/pause/resume/get_task/report读取一致。路由矩阵：未标记+research-v1+legacy/v1→旧图；双标记+research-model-v2+confirmed v2+budget/consent→新图；其余组合fail closed。CLI显式v2确认后才派发，无环境变量偷切换 |
| workflow.py / graph.py / ledger coordinator | 两张独立StateGraph，调用前从DB路由；v2不调用require_deterministic_run或其旧异常→普通failed处理分支。封存/HTTP/finish/publish每一步都遵守模型控制；新payload builder、config-v3和v2摘要不改变旧payload解释 |
| report.py / SQL guards | owner读取条件扩为v1/v2或model标志，不能只改API。旧persist_report仅旧路由；模型走cr_model_publish_report；report schema仍research-report-v1，adapter区分模型。普通SQL写入模型report/成功终态必须负测拒绝 |
| readiness / migration / bootstrap | 每个实施小单元同步BASELINE_REVISION、schema guard、角色属性、RLS和配置示例；API/worker/CLI/checkpoint都要求当前精确head，版本不匹配在副作用前拒绝。迁移只在新隔离PG验证，此设计不运行或部署迁移 |

Web/API响应显式增加task业务状态与可选`model_notice`封闭码投影，拒绝返回台账row/payload/raw error。状态展示如下：

| 内部状态/控制 | 用户所见与可用动作 |
| --- | --- |
| pending v2 | 需确认计划；展示发送哪些资料、用途、供应商/模型、请求/token限制、最高费用和有效期，显式确认/拒绝；入口disabled时说明尚不可执行 |
| PREPARED/有效执行 | 排队中/研究中；可暂停或取消，取消不承诺撤回已发送资料 |
| STARTED失联或执行UNKNOWN | 正在核对（reconciling），说明结果不确定、不会自动再次生成；费用未知需核对，没有普通重试按钮，不声称后台自动查询供应商 |
| paused/cancelled + STARTED/UNKNOWN | 主状态优先显示暂停/取消，附结果/费用尚待核对；不能通过恢复绕过在途请求 |
| SUCCEEDED draft但未发布 | 仍是研究中/可恢复步骤，不能展示报告成功；撤权、证据失配或暂停需明确停止原因 |
| 已发布succeeded + UNKNOWN/REPORTED费用 | 报告已生成，附费用未知/待核对提示；不能把REPORTED显示成已支付或费用UNKNOWN把成功报告改为失败/无限核对 |
| FAILED | 可信中文失败原因/下一步；资料缺失或授权过期等明确提示需新计划，未知错误安全回退；已发送费用可能仍待核对 |

UI不显示内部fence/permit/checkpoint、余额、key或原始响应；用户确认页需要价格和最高费用的可理解摘要，不能省略费用确认。401/403或跨owner返回既有安全错误，409用于过期revision/digest/控制冲突，schema/输入非法沿用422，缺少可用模型配置沿用可解释的服务不可用错误。无新自动重试/轮询副作用，暂停/取消只按控制API持久化，已发布报告继续授权读取。

## 7. 最小实施分单元和验收

1. **D1 文档审查（本单元）**：只完成本 ADR、验证记录和交接同步；检查 UTF-8/NUL/链接/范围，禁止代码、迁移、测试和外部服务写入。
2. **G1-A schema/consent**：新增 v2 schema、确认与受限迁移；真实隔离 PostgreSQL、RLS、不可降级和 Outbox 原子性负测。
3. **G1-B graph/ledger adapter**：实现 v2 ID 状态和受限函数；本地合成 HTTP 只验证单 POST、严格 decode、draft/hash、fence 和 checkpoint 版本隔离。
4. **G1-C recovery/finalize**：子进程强退、真实隔离 PG、checkpoint 恢复、Celery redelivery/fail-expired、来源回读和受限发布；关键矩阵必须证明 0 重发/0 额外 attempt/hold 不误退。
5. **G1-D 联合 UI/API**：仅在上述通过后接入确认、状态映射和已发布报告幂等读取；不把内部账本塞进用户流程。
6. **另立授权单元**：供应商文档/价格/上界、真实付费额度、生产部署、既有服务器 Redis/MinIO/IAM、备份和完整 S4 评测。D1 不访问服务器、既有 key/预算或付费接口；不扩展 S4 的 32 项矩阵。MinIO 只保留既有实例/桶约束，CSV 不再追查，也不宣称事件结案。

通过上述单元前，默认保持 deterministic/旧 v1 路由，G1 入口 disabled。任何实现若需要改变 0012–0015、扩大权限、采用真实价格或部署，必须单独提出设计和审查。

各实施单元只在自己完整边界通过后提交推送并交独立审查，不把全部G1堆成一次提交。关键验收至少覆盖：v1确认不可用于v2、确认/预算/Outbox任一步失败整体回滚和并发唯一；错owner/workspace/NULL/缺consent/越cap/过期账户拒绝；完整个人/JD/问题进入payload且日志/checkpoint无正文与key；seal后重启不采集/换来源；START提交未知0重发；SUCCEEDED跨同run新lease复用0POST；旧run不能借result；来源删除/字节失配/授权撤销/暂停与发布竞争；report/claim/citation原子性和发布后checkpoint失败只读返回；普通cr_app直接模型发布拒绝。测试替身只在明确测试中出现，真实隔离PG/checkpoint和HTTP计数必须有实际命令、exit与清理证据，不以设计矩阵勾选冒充运行结果。

本设计不增加运行依赖，不替换LangGraph/FastAPI/SQLAlchemy/Alembic/PostgreSQL/pgvector/Celery/Redis/Next.js技术栈。受控schema升级后的止损仅关闭新入口、停止新领取并保留账本/hold；不自动downgrade或启动期待0015的旧二进制，不删除UNKNOWN。生产迁移、备份与版本回退须另立维护单元。
