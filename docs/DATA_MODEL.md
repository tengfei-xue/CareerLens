# 数据模型与一致性约束

## 学习资料的检索进度

迁移 `0122_learning_search_cursor` 在 `learning_results` 保存下一次手动检索页，按工作区、用户、岗位和方向独立推进。历史记录从第一页开始，岗位或背景修订变化后重新从第一页检索。服务商每页 15 条，当前接口最多查询 66 个完整页，排序后每次最多保留 8 条。游标和结果同事务写入，自动推荐的领取、调度与计数保存在 `learning_refreshes`。

## 岗位进度与面试复盘

迁移 `0118_role_progress` 新增 `role_progress` 和 `interview_reviews`。两张表按工作区和个人账号隔离，外键指向保存时的岗位版本。岗位归档期间禁止写入进度与复盘，恢复后可继续使用。进度更新、复盘编辑各自维护修订号，岗位原文沿用 `role_versions` 的不可变历史。

迁移 `0119_review_feedback` 为复盘增加可空的 `rejection_reason`。仅未通过的轮次可以记录原因，历史记录保持空值，修改为其他结果时清空原因。面试汇总只返回分类计数、候选练习和报告索引。

个人数据导出、删除预览和删除事务覆盖两张表，先删除复盘和进度，再删除岗位版本。复盘笔记仅在复盘和个人数据导出中读取。

## F1 管理访问审计

该阶段迁移 head 为 `0036_audit_upgrade_session`。`admin_access_events` 追加保存当前工作区的管理授权结果：操作、当时角色和时间，不保存用户内容、IP 或错误文本。应用只获指定列的 INSERT 和受 RLS 约束的 SELECT，不可更新、删除、指定 ID 或回填时间。有效 owner/admin 可查看本工作区记录，成员仅能在数据层读取自己的记录；管理查询接口仍要求管理员。此前的 0032/0033 描述保留历史范围。0035 将策略指纹规范为排序后的角色名称，避免恢复时角色 OID 变化造成误报；预期值从独立标准策略构建，升级不会认可既有策略漂移。0036 修复迁移连接的临时 schema 被误判为执行器持久 CREATE 权限的问题；仅排除当前连接自身的临时 schema，仍拒绝额外持久 schema 授权。管理 API 与审计界面已接入，完整运行与视觉验收另行记录。

## F1 个人偏好与资料收藏

该阶段迁移 head 为 `0032_user_preferences`。`saved_resources`保存owner/workspace隔离的收藏与笔记，移除保留墓碑且不改写来源引用；`user_preferences`保存默认Agent任务时长和显示时区，使用expected_revision防止覆盖。默认读取不新增记录；偏好不授权个人资料处理，也不修改已创建任务。具体接口与验证边界见[偏好记录](validation/F1-PREFERENCES.md)、[收藏记录](validation/F1-SAVED-RESOURCES.md)。以下早期head描述保留其历史范围。

## 当前实现补充：S4-1 投递恢复

该阶段迁移 head 为 `0029_role_archive`，应用 readiness 与权限/catalog
fingerprint 同步检查该 head。下文 G1-C 等 head 记载保留各自历史时点。

个人背景由 `profile_versions` 保存不可变修订；岗位由 `role_versions` 保存
owner/workspace 隔离的岗位原文、来源 URL、城市及修订。岗位保存、归档、恢复均
追加版本，通过 `expected_revision` 防止覆盖并通过 `request_id` 重放同一回执；
归档不删除原文或历史。列表默认返回各岗位最新的未归档版本，`archived=true`
返回最新已归档版本。旧非归档版本的内容摘要保持不变，历史保存请求仍可重放。
API 目前使用服务端配置的受控本地主体，这不代表公开多用户认证已经实现。

任务与成果集合分别由 `GET /v1/research-tasks` 和 `GET /v1/research-results`
读取，始终限定服务端主体的 owner/workspace。支持 `limit`（1–100）、不透明
`cursor`、目标/任务 ID 的字面搜索 `query`、`status`、`role_id`、`task_kind`、
`deliverable`、`date_from`、`date_to` 和 IANA `timezone` 筛选。日期按指定时区的
自然日边界转换为 UTC；游标绑定全部筛选条件，不能跨筛选条件复用。返回 `items`
与 `next_cursor`，不返回用户 ID、工作区 ID 或输入快照。任务按更新时间/ID倒序，
成果按完成时间/ID倒序且当前运行与任务均为 succeeded/partial。目录项只投影当前
运行的任务类型、岗位快照标题/公司、产出物、generation 和当前可读报告修订号；
不提供历史 run 浏览接口。
`report_available` 根据当前运行的真实报告记录判断；模型任务必须存在 publication，
不能用旧报告表代替发布回执。终态但没有可读报告时返回 false。游标不是认证凭据，
分页期间状态变化可能改变成果排序；刷新从第一页读取。现有旧任务按 ID 的工作区
读取范围不在本次集合接口变更中调整。此实现未新增表或变更迁移 head。

Outbox 新增非负 `delivery_no`；原始及模型消息保持 0，明确的非模型
`research-v1` 补投以正数 epoch 追加 `research.run.delivery`。唯一键包含
workspace/run/event_type/resume_no/delivery_no。补投与对应
`research_delivery_scheduled` 事件同事务提交，由延迟约束核对绑定；已发布
历史不可重置，补投身份、载荷与事件不可改写。原有 lease/fence、checkpoint
写入及报告/终态原子提交约束不变；历史 migration 不改写，0026 不支持有损降级。

自动扫描仅处理当前 owner/workspace 内 queued 或 lease 已过期的 running v1；
排除模型标记、operation、暂停/取消和终态。最新消息发布满五分钟且无 pending
补投，并满足五分钟事件冷却后才可追加；五次自动补投后以 worker_lost 收敛。
手动恢复同样追加投递，以精确匹配的 resumed 事件区分，不消耗自动补投额度；
仅 task owner 可恢复，旧 deterministic 任务其他读取权限没有随之改变。worker
在 claim 与重试耗尽终态写入时核对 generation/resume/delivery，拒绝旧 epoch。

这是实现契约说明，验收状态及真实验证范围见
[S4-1 记录](validation/S4-1-RELIABILITY.md)；不代表最终 Runtime 验收通过。

## 当前实现补充：G1-C

源码迁移 head 为 `0022_checkpoint_model_owner`。0021 增加 owner 绑定的 `model_report_publications` 和受限原子发布函数；每 run 唯一 publication，绑定 operation/result hash/seal。首次发布验证当前 lease/fence、授权、控制和证据，已发布报告经 owner 授权只读返回，无须重获已释放的 lease。

0022 针对真实 saver 测试暴露的同 workspace 跨 owner 读取缺口，为 `checkpoints`、`checkpoint_blobs`、`checkpoint_writes` 追加 RESTRICTIVE owner 策略。v2 或其他带模型标记的任务仅 task owner 可读写；旧 deterministic 任务的 workspace 可见范围保持原约定。既有 workspace RLS、INSERT/UPDATE/DELETE lease/fence 触发器继续生效。readiness 同步精确 head，并检查三项 owner 策略及其 USING/WITH CHECK；策略丢失、变为宽松表达式或不再 restrictive 时拒绝启动。

以上隔离 PostgreSQL 结论保留。2026-11-04 的 `FINAL-REAL-SERVICE-JOINT-01` 已对同一 persisted run 完成真实业务链和 Web/API/Browser 回读；QA-2 Final Independent S3 Exit 判定 **PASS**。原始业务 pytest `rc=1` 与所有失败记录保持，same-run续验不冒充新的业务执行。具体命令、失败证据、模型 ID 未知和 nonblocking follow-up 见 [G1-C 记录](validation/S3-MODEL-G1-C.md)与 [阶段 3 Exit Matrix](validation/S3-STAGE3-EXIT-MATRIX.md)。下文各阶段结果保留其历史时点范围。

## 1. 设计约定

- 下文是逻辑模型，不是已执行 DDL。主键推荐 UUID；时间统一 UTC、带时区，展示按用户时区转换。
- 所有用户业务记录带 workspace_id；建立包含 workspace_id 的复合唯一约束和外键，阻止跨空间关联。worker 显式携带空间上下文，不能信任模型生成的 ID。
- PostgreSQL RLS 为防御层，业务账号不使用表所有者/BYPASSRLS；连接池事务内 SET LOCAL 空间上下文。应用层鉴权、对象存储权限和向量检索过滤仍必须实现。
- 状态变更使用 version 乐观锁；必要处 SELECT FOR UPDATE。业务事务写状态及事件，不把 Redis 当账本。
- 不可变来源版本与报告版本支撑复现；个人背景修订形成新版本，不覆盖历史判断的输入。

当前正式 DDL 子集包含 users/workspaces/memberships/sources/source_versions/chunks/embedding_models/chunk_embeddings，以及迁移 0007 加入的 research_tasks/runs/events/outbox/reports/claims/citations。所有业务表按 workspace 启用 FORCE RLS。来源发布规则由 ADR-0008/0009、迁移 0004/0005 落地；0006 支持 [向量封存/混合检索](HYBRID_RETRIEVAL.md)。迁移 0007 将任务状态、运行租约/fencing、投递事件及不可变报告写入正式 schema。LangGraph PostgreSQL saver 3.2.0 所需 checkpoint 表也由迁移管理，增加 workspace 列/RLS；应用运行角色不得调用会尝试 DDL 的 saver.setup()。本地身份使用 CR_RESEARCH_ACTOR_ID / CR_RESEARCH_WORKSPACE_ID，需由操作者配置受控主体，不能来自客户端或研究资料。任务提交和 Outbox 同一事务；投递网络调用在事务外，消息可能重复；worker 通过短 lease 与递增 fencing token 串行认领。业务报告和 checkpoint 非同一事务：业务报告唯一 run，崩溃后重放读取该产物；旧 fencing token 不能写报告或终态。当前本地报告适配器逐条复制已通过 `read_evidence` 的原文，不调用模型；真实 PostgreSQL/cr_app 的合成资料机制回归已有记录，真实模型研究、公开来源与业务 MinIO 链仍未验收。

S3-OUTBOX-01-R3 另已真实验证任务/Outbox 原子入库、Redis DB8 发布、worker 认领及 `failed/model_unavailable` 持久终态；失败后租约释放、幂等及真实 `cr_app` RLS 经架构师独立复核。该路径没有产生来源、checkpoint 或报告；S3 只读桶检查不证明对象业务权限链。证据及运行/恢复边界见 [服务器命令记录](validation/S3-OUTBOX-01-R3-server-commands.md)。

S3-PROFILE-PLAN-01 初始实现不新增表：合成 profile facts、一份粘贴 JD、计划及预算保存在受 RLS 保护的 run `input_snapshot`；每次修订、确认/拒绝写不可变 task event。初始和编辑态均为 waiting_user，不创建 Outbox；确认版本和摘要在同一事务写入 confirmed 状态及单一 Outbox。计划详情、报告和取消/暂停/恢复对这类任务按 task owner 校验。完整数据生命周期及设计边界见 [ADR-0011](adr/0011-synthetic-profile-research-plan.md)。

G1-A-U2追加0016 `model_run_consents`：确认快照、原始价格摘要、维护授权identity、有效期、config-v3及决定者绑定到run/budget/account/member；表FORCE RLS且不可变。0017进一步闭合所有v2/config-v3 validator，规定actor与维护授权人的稳定user→membership锁序、唯一决定事件和精确Outbox身份、commit末端有效期复核及内部入口readiness。确认组账户/run计数、attempt、usage和hold仍为零；模型发送、PREPARE/START config-v3分派、seal和最终发布未启用。

来源对象完整性由 [ADR-0012](adr/0012-source-object-integrity.md) 和迁移0011落实：DB封存manifest摘要，清单绑定原文和完整bundle的SHA256/大小。历史legacy-v1保持NULL摘要，未回填当前对象。readiness、发布、CLI和worker要求匹配schema；服务器迁移/业务MinIO验收未在R1执行。摘要只能拒绝替换，不能防存储覆盖或恢复丢失原文，备份恢复需求仍保留。

## 1.1 G1-B 证据封存与 v2 分派（2026-10-24）

迁移 0020 增加 `model_run_evidence_seals` / `model_run_evidence_seal_items`：每 run 单一 seal，scope 1–3、items 1–20，scope 与 items 双向唯一匹配，source/version/chunk 及 content/manifest/chunk/locator hash 校验；scope 的 canonical_uri/commit_sha 必须对应已确认 `source_urls`，URL 由实际 source canonical URI 动态映射，不硬编码仓库或路径偏移。首次 seal 新建全部 items，重复请求幂等；manifest/scope/items 不一致为 23505。

0020 以 0017 原 `cr_model_consent_consistent()` 为基线保留全部检查，仅将 confirmed 分支的 operation_count=0 收紧为最多一个完全绑定的 PREPARED report operation（当前 task/run、`report.generate.v1`、v2 adapter、config-v3、payload-v2、证据与 seal 相等、无 attempt/usage）。config-v3 只能使用 `deepseek-strict-profile-report-v2`，旧 v1/v2 解释保留。G1-B 已获架构独立结论 `PASS_WITH_FOLLOW_UP`，详见 [独立验收](validation/S3-MODEL-G1-B-review.md)；G1-C/G1-D 未开始。

## 2. 核心关系

源码当前迁移基线为 `0020_model_graph_adapter`；[ADR-0014](adr/0014-durable-model-operation-ledger.md) 的 R1a 增加 model_budget_accounts、model_run_budgets、tool_operations、tool_operation_evidence、tool_attempts、usage_ledger、approvals 七表，0016再增加model_run_consents，0017追加确认硬化，0018恢复consent窗口必须包含于权威账户窗口，0019把延迟一致性函数改为集合式查询并限定cr_app的flags可见范围，0020增加v2 evidence seal 和 adapter 分派。0020已获架构独立 `PASS_WITH_FOLLOW_UP`；独立证据见 [G1-B 验收](validation/S3-MODEL-G1-B-review.md)。各model表及新seal表 FORCE RLS，含空间复合外键及任务 owner 隔离；task-slot 唯一、授权/输入/证据不可变，规范 UTF-8 JSON 摘要由 Python/PG 共同算法校验。task/run 的 `model_ledger_required` 默认 false，一旦启用不可降级；旧图在客户端构建前拒绝标记任务，DB 同时拒绝这些任务的报告及 succeeded/partial，最终发布仍待 G1-C。

0019的`cr_model_ledger_consistent`保持SECURITY INVOKER、search_path、逐行延迟事件和全部七类检查，只消除循环内重复关联/聚合；末尾两个flags存在性查询另加`(current_user<>'cr_app' OR t.owner_id=public.cr_actor_id())`，使cr_app只校验本owner的model task/run预算，维护/执行身份仍按原全workspace范围。这是对既有owner可见范围缺陷的修复，不是全局跳过。D3已获架构独立验收；公开模型入口、发送与最终发布继续关闭，G1-C/G1-D仍未完成。

R1a 的只读边界是历史阶段；0013 引入的协调器经独立审查为 REVISE，0014 追加修复。R2 独立复审仍为 REVISE，R3 追加0015，全部0012–0014冻结。cr_app 对新表仍只读，只能调用受限 prepare/start/finish/fail/unknown 与带显式 lease 的 reuse 函数；executor 无登录、成员资格、BYPASSRLS 或表所有权。START 将可信 token 上界、账户/run 两层额度、hold 与 attempt 同事务提交，外层 COMMIT 确认后才给原调用栈内存 permit；HTTP 在事务外。正式 wrapper 封存完整 model-config-v2、实际 payload 和全部证据，发送/完成/复用重新授权并真实回读所有输入，结果使用稳定 claim ID。0015 的六参数 SQL reuse 显式拒绝 NULL/无效形状，完整封存值使用 IS DISTINCT FROM 比较；Python START/FINISH/FAIL/reuse 将显式 lease 的 task/run 与 DB operation 归属及封存 binding 核对。报告成功与费用 UNKNOWN 正交，缺失或坏 usage 保持 NULL/full hold，超上界持久 blocked/breached；UNKNOWN 的旧 run 保守清理权限保持，不释放 hold、不重发、不复活旧 run 或覆盖新 run/控制。维护身份仅可单向禁用账户且 version+1；审批消费、账单核对和结算继续关闭。状态事件仅含 ID/status/digest。R2 独立扩展364 passed、1 deselected、0 skipped及额外2 failed，与 R3 开发相关回归294 passed、0 skipped/deselected分别记录于 [R1b验证](validation/S3-MODEL-LEDGER-01-R1b.md)；R3 现获架构独立限定PASS_WITH_FOLLOW_UP，294 passed、0 skipped/deselected、pytest/隔离PG停止exit0，见 [独立验收](validation/S3-MODEL-LEDGER-01-R1b-review.md)；真实强退仍待R1c，未启用模型图或部署。此前既有 MinIO 受限 STS 的发布/回读已通过 [独立验收](validation/S3-EXISTING-MINIO-INTEGRITY-01-review.md)，上文“未验收”为早期工作包边界；持久 worker 身份和应用部署仍保留。

```mermaid
erDiagram
    WORKSPACE ||--o{ PROFILE_FACT : owns
    WORKSPACE ||--o{ JOB : owns
    WORKSPACE ||--o{ SOURCE : owns
    SOURCE ||--o{ SOURCE_VERSION : versions
    SOURCE_VERSION ||--o{ CHUNK : contains
    JOB ||--o{ REQUIREMENT : requires
    WORKSPACE ||--o{ RESEARCH_TASK : creates
    RESEARCH_TASK ||--o{ RESEARCH_RUN : executes
    RESEARCH_RUN ||--o{ CLAIM : produces
    CLAIM ||--o{ CITATION : supports
    CHUNK ||--o{ CITATION : locates
    REQUIREMENT ||--o{ MATCH_ASSESSMENT : evaluates
    RESEARCH_RUN ||--o{ MATCH_ASSESSMENT : produces
    RESEARCH_RUN ||--o{ REPORT_VERSION : generates
    RESEARCH_RUN ||--o{ TOOL_OPERATION : invokes
    WORKSPACE ||--o{ MEMORY : remembers
```

图为核心子集；审批、执行事件、计划、Outbox、订阅及关联表见下文。

## 3. 表与关键字段

| 实体 | 关键字段 | 约束和用途 |
| --- | --- | --- |
| users / workspaces / memberships | external_subject、issuer、workspace_id、role | issuer+subject 唯一；初始每用户一空间，保留成员模型但不承诺团队协作 UI |
| profile_versions | revision、confirmed_by、created_at | 个人背景版本快照 |
| profile_facts | profile_version_id、kind、value_json、origin_type、source_version_id、locator、confirmation_status | 工作/教育/技能/学习/实践；区分自述、导入和确认，禁止 LLM 自动把推测标为确认 |
| jobs | title、company、source_id、active_version_id、archived_at | 岗位身份；不将公司+职位名作为唯一键 |
| requirements | job_id、job_version_id、category、normalized_term、original_text、priority、constraint_json、locator | job_version_id 引用该 job.source_id 下的 source_versions.id（非另建未定义的 job_versions 表），并校验 workspace；必须/加分/未知，硬条件不混作语义技能 |
| skill_aliases | canonical_name、alias、language、version | 只合并真实别名，如 Postgres/PostgreSQL，不把相关概念都合并 |
| sources | kind、canonical_uri、credential_ref、access_scope、active_version_id、status | JD/个人文件/网页/论文/仓库；凭据引用，不存明文 token |
| source_versions | source_id、content_hash、fetched_at、etag、commit_sha、object_key、storage_format、manifest_sha256、parser_version、index_config_version、index_status、published_at | 网页用快照，代码用 commit；原文/配置不可改；ready 即永久封存；0011 增加 legacy-v1/sha256-v1 格式及封存摘要，历史记录摘要保持 NULL |
| chunks | source_version_id、ordinal、text、tokenized_text、tsvector、locator_json、content_hash | 原文、分词索引和稳定定位；代码含路径、符号、行范围 |
| embedding_models | workspace_id、id、dimension、config_json | 已落地；配置 SHA256 身份，保存 provider/模型/维度/输入处理；维度来自配置（1..16000，须与 config_json 一致），不可改写 |
| chunk_embeddings | workspace_id、chunk_id、source_version_id、model_id、vector、windows_json | 已落地；不定长 vector，触发器校验维度等于所属模型登记维度（迁移 0092），复合绑定版本/模型/空间，保存窗口 locator/token_count，随 ready 封存；新模型新版本 |
| research_tasks | owner_id、type、goal、status、current_run_id、version、cancel_requested、pause_requested | 对外任务聚合；用户可读状态 |
| research_runs | task_id、parent_run_id、generation、status、input_snapshot、graph_version、model_config、budget、lease_owner、lease_until、fencing_token | 一次执行配置、租约和预算；旧代次禁止提交结果 |
| research_plans / plan_steps | run_id、revision、dependencies、question、expected_output、status | 计划版本和步骤依赖；约束无环 |
| claims | run_id、question_id、text、claim_type、review_status、valid_until | 已验证事实/分析判断/待验证假设；不把模型置信度当准确率 |
| citations | claim_id、chunk_id、quoted_text、locator、support_status、review_method | 每个引用可回原文；存在位置不等于支持结论 |
| match_assessments | run_id、requirement_id、assessment、reason、unknowns | 状态：supported/self_reported/insufficient/conflicting/not_met；不默认输出百分比分 |
| match_fact_links | assessment_id、profile_fact_id、relation | 关联个人背景各类事实，不只关联项目 |
| report_versions | task_id、run_id、revision、schema_version、body_json、markdown_object_key、status | 不可变发布产物；每 run+revision 唯一 |
| preparation_items | task_id、origin_report_id、title、priority、estimated_hours、due_at、status、user_override | 用户完成与 Agent 生成区分，重规划保留人工修改 |
| memories | subject、kind、value_json、source_refs、valid_from、valid_until、status、supersedes_id | proposed/confirmed/rejected/stale；可纠正、过期、删除 |
| subscriptions | source_id、schedule、auto_research、next_check_at、last_result_hash | 避免每次轮询均生成研究 |
| dependency_links | source_version_id、claim_id / memory_id / report_id | 变更影响分析，不物理修改旧报告 |

## 4. 运行支撑模型

| 实体 | 关键字段与约束 |
| --- | --- |
| tool_operations | run_id、logical_operation_id、idempotency_key、payload_hash、classification、status、remote_operation_id、result_ref、attempt_count；空间+调用键唯一 |
| tool_attempts | operation_id、attempt_no、started_at、ended_at、error_class、request_summary；单次请求留痕，敏感参数脱敏 |
| approvals | run_id、operation_id、plan_version、payload_hash、expires_at、decision、decided_by；一次性消费、过期不可继续 |
| task_events | task_id、run_id、seq、type、payload、created_at；task+seq 唯一，供 SSE 重放，序号事务分配 |
| outbox_events | event_id、aggregate_id、type、payload、published_at、attempts、next_attempt_at；投递可重复，消费需去重 |
| api_idempotency | workspace_id、route、key、payload_hash、response_ref、expires_at；键相同参数不同返回 409 |
| usage_ledger | run_id、operation_id、provider、model、tokens、reserved_cost、actual_cost、pricing_version；成本未知保留 unknown |
| ingestion_jobs | source_version_id、stage、status、retry_count、error；解析/Embedding 完成前不可设为有效索引 |
| audit_logs | actor、action、resource_ref、result、request_id；不放原始简历/源码/凭据 |
| export_jobs | report_version_id、format、status、object_key、expires_at |
| deletion_jobs | workspace_id、scope、status、progress、requested_at、completed_at；异步删除可重试 |

LangGraph checkpoint 使用框架提供的 PostgreSQL schema，业务不直接依赖其内部表结构。thread_id 对应稳定 run_id；同一 run 的崩溃恢复保留 thread_id，generation/fencing_token 是业务执行所有权代次，不通过修改 checkpoint_ns 隔离。终态重试或不兼容图升级创建关联的新 run/thread；checkpoint_ns 留给框架的子图路由。迁移 0009 的数据库触发器在每次 checkpoint 写入时验证 workspace、run、owner、fencing token、有效 lease 及任务未取消/暂停。迁移 0010 为 checkpoints、checkpoint_blobs、checkpoint_writes 实现 DELETE trigger：thread_id 必须为 UUID，workspace、owner 和 fencing token 上下文必须存在；待删除行 workspace 必须匹配上下文，run 必须仍绑定为任务当前 run 且处于 running，lease owner/token 必须匹配且 lease 有效。

DELETE fencing 的真实运行阻塞已在同会话 S3-DB-VALIDATE-01-R3 解除：专用 PostgreSQL/cr_app 四文件回归 `108 passed, 1 deselected, 0 skipped`，覆盖拒绝后三表记录保留；执行工作树/blob 及未在纯 HEAD 单独重跑的边界见 [交接记录](DEVELOPMENT_HANDOFF.md)。本次远端失败路径在模型检查处结束，没有 checkpoint，不能替代或扩大该历史 DELETE 证据。真实 PostgreSQL saver 的合成资料确定性成功路径已有记录；业务表仍是任务状态、权限和对外产物的权威来源。报告只复制已核验原文，不代表真实模型研究或公网/MinIO 链通过。依据见 [ADR-0002](adr/0002-replay-and-operation-boundaries.md)。

## 5. 索引与检索边界

- 常用过滤：workspace_id、有效 source_version_id、source kind、访问范围、时间区间。
- 关键词：分词后 tsvector GIN；代码标识符和中英文缩写测试单独覆盖。
- 向量：固定 Embedding 模型/维度的 HNSW 索引；pgvector 过滤下 ANN 召回不足时测试迭代扫描、扩大候选或小集合精确检索，不能先全局召回再仅在 UI 隐藏他人结果。
- 来源去重：空间+canonical_uri；版本去重：source_id+content_hash+解析/索引配置版本。仓库文件按 commit/path 定位。
- 引用默认保留 chunk 和来源版本，不能资料刷新后把旧行号映射到新 commit。
- 初始不做跨用户向量/文件去重，以降低隐私泄漏和删除耦合。

## 6. 一致性与更新事务

创建任务、任务状态变更、最终报告发布分别是短事务；网络和模型调用不持有数据库长事务。模型结果先校验，再在带 fencing token 的提交事务中保存。

新来源解析完毕并建立所需索引后，在一个事务中切换 active_version，写入影响事件。失败的新版本不影响旧版本检索。报告发布通过稳定 report ID/版本唯一键幂等写入，避免 worker 崩溃后多份重复报告。

正式数据库边界：pending/indexing/failed 是构建态，可 INSERT/DELETE chunk，UPDATE chunk 始终拒绝。置 ready 自动设置不可清除的 published_at；之后禁止追加、修改、删除重建或回退构建态。chunk 写入和发布锁同一 source_version 行，竞争串行化，旧快照失败须回滚。active_version 只允许同来源已发布 ready 版本。新解析/配置创建新版本，旧引用不迁移。取消激活后可将版本标记 deleted，状态不可复活；已发布版本/chunk 的物理删除暂不开放，未来按受控维护/隐私清理流程另行设计。

数据库事务不能覆盖 S3 或外部工具：对象先暂存、落库确认后标记可用，清理器回收孤儿对象；删除采用 tombstone 加清理任务，防止数据库已删而对象仍可下载。

## 7. 数据保留、导出和删除

建议默认值，实施时在隐私说明中确认：

- 个人档案、用户保存报告及来源保留至主动删除；未完成上传 24 小时后清理。
- 已完成任务检查点保留 30 天、脱敏执行事件/工具日志 90 天；过期后保留报告和汇总指标，不承诺恢复已清理的检查点。
- 临时导出文件保留 7 天，下载签名链接分钟级有效；访问仍受空间权限约束。
- 删除来源先禁止访问和召回，再处理原文、chunk、向量、缓存和关联记忆；保留报告时把已删除私人引用移除并提示来源已删除，不能通过 checkpoint 或旧导出泄露内容。
- 删除账户立即撤销会话、停用任务及签名访问入口；在线主存、索引、缓存、checkpoint、观测副本和导出在 7 天内完成清理。
- 加密备份默认滚动保留 30 天，删除数据随备份到期消失；恢复后必须重放删除清单再对外开放。不可向用户承诺备份中立即物理消失。
- 删除状态向用户可见；保留必要的脱敏合规审计记录，不保留已删除资料正文。
