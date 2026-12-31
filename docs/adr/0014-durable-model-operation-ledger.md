# ADR-0014：研究报告模型的持久调用台账与费用预留

日期：2026-10-22；实现状态更新2026-10-23。状态：**R1b-R3及R1c-R1独立PASS_WITH_FOLLOW_UP；G1-D1设计已交付，待独立审查**，证据见 [R1b独立验收](../validation/S3-MODEL-LEDGER-01-R1b-review.md)、[R1c独立验收](../validation/S3-MODEL-LEDGER-01-R1c-review.md) 和 [G1-D1记录](../validation/S3-MODEL-G1-D1.md)。R1c独立36 passed、529.53秒，pytest/隔离PG停止exit0；限定关键真实强退窗口，非模型图/checkpoint/最终发布通过。原R1b及R2的REVISE保留历史；G1-D1只完成设计，G1仍未启用。任务：S3-MODEL-LEDGER-01。

本文前8节为审定设计，不代表全量实现。R1a已开始本地schema/安全边界实现，限定进度与实际证据见 [R1a记录](../validation/S3-MODEL-LEDGER-01-R1a.md)；仅新隔离集群验证，没有服务器操作或模型请求。实现以架构师单项派发为准，不自动授权后续单元。验收矩阵和D1文档检查见 [D1记录](../validation/S3-MODEL-LEDGER-01.md)，架构决定见 [独立审查](../validation/S3-MODEL-LEDGER-01-review.md)。沿用 [ADR-0002](0002-replay-and-operation-boundaries.md)、[ADR-0013](0013-explicit-model-report-gate.md) 和 [逻辑数据模型](../DATA_MODEL.md)，不建立通用工具平台。

## 1. 现状、复用与缺口

| 已读实现 | 可复用 | 不能据此声称已具备 |
| --- | --- | --- |
| research/tasks.py、迁移0007/0008 | task行锁、current_run_id、run generation、lease_owner/lease_until/fencing_token、Outbox及不可变事件 | claim_run可接管过期lease；fail_expired_run目前会关闭worker_lost；resume_task会重新派发。这些都没有检查模型在途请求，不能直接用于模型恢复 |
| tenancy.py、迁移0003 | 显式WorkspaceContext、事务内actor/workspace、活跃成员、受限cr_app、FORCE RLS | GUC不是身份认证；数据库不能识别操作者是不是人。受信服务负责认证，不能信任客户端/模型传入ID |
| 迁移0009/0010 | checkpoint写入/删除的run/owner/fence/lease保护 | 0009 INSERT/UPDATE触发器没有检查cancel/pause；不能照抄后宣称覆盖取消竞争。现有保护也不是HTTP幂等 |
| report.py、迁移0007 | persist_report先锁task再核验run，报告唯一run，不可变claims/citations，报告和任务succeeded同事务 | 这是最终发布；不能用它保存中间模型结果而提前宣布任务成功 |
| generation.py、model_http.py | 固定endpoint/模型、严格schema、请求/响应限额、单次HTTP、前后证据回读、draft映射 | 实例锁存和GenerationBudget仅为单调用结构限额；重建实例或进程会丢失锁存。HTTP成功响应未保存usage，尚无可信计费解析/核对 |
| plans.py、planning.py、run.input_snapshot | profile-plan-v1已确认revision/digest，确认和Outbox同事务 | 没有独立research_plans表，没有持久模型处理授权或费用上限；旧公开URL任务没有已确认计划，不能默认获准调用模型 |
| source_versions/chunks、迁移0004/0005/0006/0011 | ready封存、复合FK、完整manifest摘要、read_evidence读前后授权及字节/locator核验 | 存储摘要不能防覆盖；授权回读和HTTP不可能成为同一事务 |

拟增加一次报告调用的最小tool_operations/tool_attempts/usage_ledger子集及必要的预算、证据关联、人工核对记录。S0仅是历史机制探针，不导入其回查接口、额度或身份。本设计不增加依赖、不改栈，MinIO未来仍只复用现有实例和 `cr-s1-local-e41d9ed6cf` 桶。

## 2. 稳定身份、快照与checkpoint

服务端在PREPARE短事务中分配UUID `logical_operation_id`（同时为tool_operations.id），不可由模型、消息、checkpoint或请求方选取。固定 `operation_slot='report.generate.v1'`。唯一 `(workspace_id,task_id,operation_slot)` 在此最小版本中覆盖整个task，而非包含payload/generation的唯一键；同task仅允许一次报告生成逻辑操作。重进节点先按slot读行，再核对绑定，绝不先new generator。不同payload、run或计划绑定返回 `model_operation_conflict`，不能另换ID插入。

同run恢复保留ID及 `thread_id=run_id`；owner/fencing变化只记录在attempt，不进入逻辑身份。真正新run不能接管原run的成功draft，也不能突破task-slot唯一键。当前最小方案不提供同task的模型修复或再次生成；终态后确需重新生成，须另外明确授权的新task及新确认计划，关联旧task/operation用于审计，仍消耗同一有效预算账户。账户有执行UNKNOWN即冻结新发送；费用UNKNOWN本身靠全额hold约束，不单独冻结。新建账户只能由受控维护授权，不能由worker重置额度或消除旧预留。后续若放开同task多操作，必须另作revision/授权设计，不能临时改slot。

规范版本 `model-binding-v1`：JSON对象key字典序，UTF-8、ensure_ascii=false、紧凑分隔、禁止NaN/重复key；UUID小写标准格式、整数十进制，列表按已封存顺序。不对原文做Unicode/空白归一。绑定manifest不含全文：workspace/task/run、计划schema/revision/digest、目标SHA256、provider/model、固定endpoint标识、graph/prompt/report/tool-schema/adapter版本及源码配置摘要、公开非秘密参数（thinking、max_tokens、字节及超时限额）、授权账户/配置版本、ordered evidence digest。数据库核对每项与所属run/授权快照一致。

`payload_sha256`是最终实际发送payload bytes的SHA256；另存 `binding_sha256`、`payload_bytes`。构建器版本须固定，恢复时若重建bytes不相同则拒绝，不能重新生成提示词。payload hash也涵盖工具schema、系统提示和全部证据文本，但不包含Authorization header/key。全文只在调用进程内存在，不作为SQL参数传入或落台账；DB用内建sha256核验不含全文的绑定manifest及已有业务目标/证据摘要，payload hash由受信builder计算，DB校验形状和重入一致性。业务侧须可信地使用同一份不可变bytes发送，数据库无法仅凭hash验证实际提示内容或远端收到的内容。

每条输入证据在tool_operation_evidence封存ordinal、eN、source/version/chunk、source content_hash、manifest_sha256、chunk_sha256、locator_sha256和locator_json。eN只在此操作内有效。预读取全部输入的真实read_evidence后，按封存版本构建payload；新链暂仅接受sha256-v1且manifest非NULL的ready版本，不回填legacy摘要。ordered evidence digest包含以上所有字段；不记录对象地址、原文或外部URL到调用日志。

模型图的checkpoint只增加 `model_operation_id`、已封存结果所属同一operation ID、task/run/plan稳定ID及步骤/稳定错误码；不保存payload、key、原始响应、费用余额或可授权重发的标记。证据列表从业务关联表取得，draft从SUCCEEDED行取得。当前research-v1会保存references/quotes/report全文，**不在D1迁移它**；未来独立research-model-v2图使用ID状态，不兼容旧checkpoint，不改checkpoint_ns来偷换图版本。

## 3. 拟定DDL及数据库写入边界

拟定迁移文件 `0012_model_operation_ledger.py`，revision `0012_model_operation_ledger`，down_revision `0011_source_integrity`（实现时如head变化先重新审查，D1没有占用版本）。不新增research_plans；已确认快照仍在run，另以不可变授权行封存其digest。research_tasks与research_runs各拟增加 `model_ledger_required boolean NOT NULL DEFAULT false`，用于父行/本行可直接判断的不可降级门禁，避免依赖RLS隐藏子行后的NOT EXISTS。所有新表使用UTC timestamptz；SHA为64位小写hex，JSON有类型/大小CHECK，UUID不跨空间裸连，FK均NO ACTION，不允许级联删除历史。

以下字段除明确写NULL外均NOT NULL；workspace_id均FK workspaces(id)。`w`仅为下表中workspace_id的简写，实际DDL使用全名。

类型约定：所有*_id为uuid（provider_request_id/evidence_id为text例外），hash为varchar(64)，status/版本/稳定错误码为有界text（拒绝任意消息），version及operation_version为bigint，revision/ordinal/attempt_no/fence/http_status为integer，时间为timestamptz，JSON为jsonb。provider固定deepseek、model固定deepseek-flash，endpoint不能配置，配置只能含显式白名单参数。reason/error码上限64、供应商request_id上限128、版本/slot上限128；price与JSON字段另有闭合schema，不接受任意键和key/secret。账户价格/上限/有效期/owner不可原地改写，撤销仅enabled=false或blocked=true；新授权创建新版本，不改旧账。

| 表 | 字段与键 | CHECK、关系与索引 |
| --- | --- | --- |
| model_budget_accounts | PK(w,id)；authorization_version text、owner_actor_id/authorized_by uuid、authorization_evidence_sha256、provider/model/currency text、pricing_version text、pricing_json jsonb、pricing_sha256；enabled bool默认false、valid_from/expires_at、authorized_at；request_limit/input_token_limit/output_token_limit/cost_limit_micro bigint；requests_committed/input_tokens_committed/output_tokens_committed/held_cost_micro/settled_cost_micro bigint默认0；blocked/breached bool默认false、version bigint默认1、created_at | owner及authorized_by各FK(w,actor)→memberships(w,user_id)；UNIQUE(w,authorization_version)；currency固定CNY，所有额度/计数非负，version>0，expires>valid_from，非空版本；正常账户committed≤limits且held+settled≤cost_limit，允许显式breached标志的已核对超额，breached必须blocked。pricing_json有封闭schema，金额均整数；限额零即禁止相应消费。索引(w,enabled,expires_at) |
| model_run_budgets | PK(w,run_id)；task_id/account_id、plan_schema/revision/digest、authorization_digest、authorized_by uuid、authorized_at、config_json/config_sha256、request_limit/input_token_limit/output_token_limit/cost_limit_micro bigint；同类committed/held/settled bigint计数默认0、blocked/breached bool默认false、version bigint默认1、created_at | FK(w,task_id,run_id)→research_runs(w,task_id,id)；FK(w,account_id)→accounts；FK(w,authorized_by)→memberships(w,user_id)；UNIQUE(w,run_id,account_id)；plan_revision>0，配置/计划/额度创建后不可修改；run caps≤账户初始授权caps，非负及breached保护同上；绑定活跃task owner及同provider/model。此表是已批准模型预算快照，不是旧run.budget JSON的自动升级 |
| tool_operations | PK(w,id)；task_id/run_id/account_id、operation_slot、classification固定paid_model、status、plan_revision/plan_digest、binding_json/binding_sha256、payload_sha256/payload_bytes、provider/model、adapter_version/report_schema/config_sha256、result_json NULL、result_sha256 NULL、error_code NULL、version、created_at/updated_at | FK(w,task_id,run_id)→runs；FK(w,run_id,account_id)→model_run_budgets；UNIQUE(w,task_id,operation_slot)、UNIQUE(w,id,run_id)、UNIQUE(w,id,account_id)；status仅PREPARED/STARTED/SUCCEEDED/FAILED/UNKNOWN；payload_bytes在1..131072；binding/config不可改；SUCCEEDED必须有result_json/hash且error_code NULL，其他状态结果必须NULL；结果规范JSON bytes≤1048576；result_sha重算；version>0。索引(w,status,updated_at) |
| tool_operation_evidence | PK(w,operation_id,ordinal)；evidence_id、source_id/source_version_id/chunk_id、source_sha256/manifest_sha256/chunk_sha256/locator_sha256、locator_json | FK(w,operation_id)→operations；FK(w,source_id,source_version_id)→source_versions(w,source_id,id)；FK(w,source_version_id,chunk_id)→chunks(w,source_version_id,id)（0006已有该UNIQUE）；UNIQUE(w,operation_id,chunk_id)、UNIQUE(w,operation_id,evidence_id)；ordinal在1..20，evidence_id等于'e'与ordinal十进制值的拼接；hash/locator匹配真实封存行，全部不可更新/删除 |
| tool_attempts | PK(w,operation_id,attempt_no)；run_id、owner、fencing_token、status、started_at、network_deadline、ended_at NULL、error_code NULL、http_status NULL、response_sha256 NULL、provider_request_id NULL | FK(w,operation_id,run_id)→operations(w,id,run_id)；attempt_no固定1，fence>0，owner非空且≤128；status仅STARTED/SUCCEEDED/FAILED/UNKNOWN，与operation一一同步；deadline>started且≤started+60秒，完成时ended_at非NULL；http_status NULL或100..599；request_id仅受限长度的非可信供应商元数据，不能据此恢复/鉴权。无key、全文或任意错误堆栈 |
| usage_ledger | PK(w,operation_id)；account_id、pricing_version/pricing_sha256、request_units固定1、reserved_input_tokens/reserved_output_tokens/reserved_cost_micro；cost_status；held_cost_micro/settled_cost_micro；reported_input_tokens/reported_output_tokens/reported_estimate_micro NULL；invoice_cost_micro NULL、reconciliation_id NULL、version、created_at/updated_at | FK(w,operation_id,account_id)→operations(w,id,account_id)；FK(w,account_id)→accounts；cost_status仅RESERVED/UNKNOWN/REPORTED/RECONCILED；全部数值非负，reported字段全NULL或全部有效，invoice及reconciliation只在RECONCILED非NULL；未核对时held=reserved且settled=0，核对后held=0且settled=invoice；请求/token预留永不因请求失败或结算而回退。原始预留/price不可改 |
| approvals | PK(w,id)；operation_id、account_id、actor_id、decision、operation_version、binding_sha256、payload_sha256、plan_digest、pricing_sha256、evidence_sha256、reason_code、invoice_cost_micro NULL、expires_at、consumed_at NULL、created_at | FK(w,operation_id,account_id)→operations；FK(w,actor_id)→memberships；decision仅STOP_KEEP_HOLD/RECONCILE_BILLING；reason为封闭码，凭据/原始账单不入JSON；invoice仅billing决定允许；UNIQUE(w,operation_id,id)及UNIQUE(w,operation_id,operation_version,decision,evidence_sha256)防重复消费；过期/版本/摘要任一不符拒绝。本子集不发放RETRY或ADOPT_LATE_RESULT能力 |

usage_ledger.reconciliation_id再以复合FK(w,operation_id,reconciliation_id)→approvals(w,operation_id,id)绑定核对记录；approval与usage关联在同事务校验，必要FK DEFERRABLE INITIALLY DEFERRED。延迟约束触发器在提交时核对account计数=sum(其所有usage预留/持有/结算)，run_budget计数=sum(所属operation的usage)，STARTED及之后恰有attempt1与usage、PREPARED均无二者；SUCCEEDED/FAILED/UNKNOWN时attempt同态。没有usage的发送前FAILED是唯一无attempt终态。跨表规则不能只在Python检查。

绑定snapshot不能仅依赖Python：新表触发器拒绝改identity/payload/plan/evidence/price/初始预留和删除；合法状态及version严格单步CAS。model_run_budgets创建和task/run的model_ledger_required置true在同一事务完成，以延迟约束验证授权run对应预算且父task标记一致；没有预算不能私自标记run，true永不改false。标记task的写触发器冻结goal/owner；标记run的触发器冻结input_snapshot/graph_version/budget/generation/task_id。两者均要求actor=task.owner，隐藏的授权子行不能使冻结条件变成false。有效入口先显式锁task再锁run，行触发器只做本行不变性及owner检查，不在已锁run之后反向追加task锁；并发标记与旧run更新需真实PG证明最终确认摘要一致，否则整体回滚。不得通过改快照绕过确认。task.current_run_id切换、新run分配不删除旧操作，仍受slot及账户blocked约束。来源摘要以DB封存行核验，不信任传入hash。

新表全部ENABLE/FORCE RLS：USING和WITH CHECK均要求w=cr_workspace_id()、存在活跃workspace/member；任务/操作/draft/授权行进一步要求task.owner_id=cr_actor_id()。预算账户仅其owner可见；关联表用其operation执行同样owner条件。不能只靠子表FK代替RLS。对与source/成员有关的状态沿用现有授权语义；拒绝空间/owner上下文缺失、已撤成员或停用账号。

**运行时最小权限提案：** cr_app对新表只有SELECT，不得直接INSERT/UPDATE/DELETE/TRUNCATE/DDL，不得修改预算授权/价格。使用专用 `cr_model_ledger_executor` NOLOGIN、NOINHERIT、非superuser、无BYPASSRLS、非表/库/schema所有者；cr_app不得成为其成员。仿照现有bootstrap先准备角色，迁移只验证属性并授予必需权限，不在产品启动时建角色。以下SECURITY DEFINER函数归该角色，固定search_path=pg_catalog,public、全限定表名、row_security=on、无动态SQL，REVOKE PUBLIC，仅向cr_app授予已列入口的EXECUTE：prepare_model_operation、start_model_operation、finish_model_operation、mark_model_operation_unknown。输入均受限schema；函数内部先验证session_user为cr_app、受信actor上下文、task owner及当前run，绝不把函数owner当用户。

executor仅获新表必要DML（无DELETE）、research_tasks/runs必要状态列UPDATE、research_task_events INSERT，以及授权验证所需既有表SELECT。PostgreSQL的FOR SHARE也需要至少一列UPDATE权限：仅向该NOLOGIN角色授予users/workspaces/sources/source_versions/chunks的UPDATE(id)、memberships的UPDATE(user_id)用于取行锁，函数不提供任何更新这些列的路径，既有不可变/封存触发器继续有效。新表和必要的workspaces/memberships/users、research_tasks/runs、sources/versions/chunks表增加**仅该角色**的显式RLS策略，条件等同现有成员/空间与task owner规则。FORCE RLS始终开启；cr_app不能SET ROLE该executor，executor无checkpoint DML。FUNCTION实现的锁、额度和状态检查是写入口，BEFORE/延迟约束触发器再校验跨表计数及状态一致性。不要把一个可伪造的GUC当作“函数内部”写许可。新增角色/策略及函数owner权限需真实cr_app负测，不复用migration管理员作为worker。

executor还需仅执行授权校验必需的cr_workspace_id/cr_actor_id等既有辅助函数；不得笼统GRANT全部函数。对approvals只允许SELECT及单次UPDATE(consumed_at)，不授INSERT给runtime函数执行角色；配置初始INSERT和人工决定INSERT仅维护身份可做。账户/已确认run预算/approvals由后续受控维护流程以既有迁移管理身份写入，有独立审计；不对cr_app开放配置或人工决定写入口。RECONCILE_BILLING消费函数只向维护身份授权，同样执行明确workspace/owner、摘要、版本、锁与额度规则，不能写模型成功/报告或提升旧worker权限。管理权限本身不是HTTP执行证据。本轮不创建这些角色或执行维护。

## 4. 锁顺序、原子状态机与发送

统一顺序：活跃user/membership/workspace授权行（固定键排序，FOR SHARE）→research_task FOR UPDATE→所涉runs按UUID排序FOR UPDATE→预算account FOR UPDATE→run_budget→operation→attempt→usage→sources按UUID FOR SHARE→source_versions按UUID FOR SHARE→chunks按UUID FOR SHARE→task event序号。单账户配置/核对只锁自身，不在锁账户后反向取其他task；需要task时从首项开始。任何修改权限或来源的路径不得反向获取task锁。涉及新链的claim/resume/fail_expired/cancel/pause/publish后续实现按此顺序分别发SQL取得锁，不依赖一个JOIN FOR UPDATE的执行计划。锁/死锁异常回滚整个短事务，可重新读取台账，不能把重试数据库事务等同重发HTTP。

| 入口/时点 | 事务与状态 |
| --- | --- |
| PREPARE | 真实read_evidence在事务外完成；短事务核验owner、当前run/lease/fence、未取消/暂停、已确认计划及有效模型授权；封存完整绑定、证据关联，operation=PREPARED、无attempt/usage。已有slot只比较并返回同ID；异payload拒绝。此时不消费预算，崩溃可用同ID重新准备 |
| START | 重建完全相同payload；前置网络开关/key格式/TLS本地初始化、输入限额检查均在发送前完成，不记录key。重新真实回读全部输入；按固定顺序锁行，验证DB时间clock_timestamp()下run当前所有权、lease未过期、取消/暂停、模型处理授权未撤销、plan/config/evidence摘要、价格仍有效、账户未blocked及所有run/account额度。必要时在独立受fence保护的步骤续租，START必须剩余lease≥网络总时限+5秒。不持长事务等待网络 |
| START提交 | 同一事务：计数及费用hold增加、usage=RESERVED、唯一attempt1=STARTED、operation=STARTED、写安全事件。全部提交后才允许一次transport.send；提交失败或确认未知时**不发送**，重连只读取。即使DB实际已提交但客户端不知，也不能重新分配操作 |
| 唯一发送 | DB事务外发送同一bytes，仅成功START事务的原调用栈拿到一次性内存permit，绑定operation/attempt/fence及截止时间，进入transport前必须检查未消费/未过期；读到STARTED的恢复者拿不到permit。实例锁存仍保留为附加保护，无自动重试/重定向/repair。发送前必须再做一次短授权/当前lease检查，失败不发送，但已STARTED仍保守UNKNOWN/保留hold；检查与HTTP间仍有不可消除的竞态 |
| 返回与FINISH | transport收齐限额内bytes；独立解析严格输出、合法usage摘要、原证据映射，并在事务外对全部绑定输入再次真实回读（比只回读被引项更保守）。FINISH锁同样行，重新核验当前owner/fence/lease、task flags、授权及封存摘要；DB最终FOR SHARE状态检查保证撤权先提交则拒绝。校验draft/hash后operation/attempt=SUCCEEDED、保存稳定draft、usage=REPORTED或UNKNOWN、写事件同事务；不发布报告、不置task成功 |
| 确定输出失败 | 当前有效fence可以把已收明确HTTP错误、拒答、结构/引文错误写成operation/attempt=FAILED；不自动再次调用。usage仍UNKNOWN或合法REPORTED，hold不因FAILED释放。发送前拒绝保持PREPARED且无消费；START之后不能凭not_sent异常释放额度 |
| 未知结果 | 超时/断连/取消等待、响应/校验结果提交失败、进程失联，均在可写时记录UNKNOWN；DB不可用则保持STARTED，恢复同样阻塞。UNKNOWN和STARTED都没有自动发送出口。5xx按UNKNOWN；429/4xx可FAILED但不能推导免费。UNKNOWN默认把account.blocked置true，task/run进入reconciling并清lease（若取消/暂停已先提交则保留其状态及UNKNOWN错误）；不伪造checkpoint |

FINISH的成功分支因来源撤权而拒绝时，可由仍有效的当前owner/fence调用负向分支记录FAILED/model_evidence_unavailable并丢弃draft；该分支不要求被撤来源仍可读，不返回任何内容、不释放hold。若连actor/lease权限也丢失，则不写，保留STARTED，之后按受限失联归类处理。取消/暂停先赢时不允许此分支伪装成功，最迟deadline后归类UNKNOWN。所有返回分支都不能把已有SUCCEEDED覆盖成失败。

durable wrapper另加以permit截止为准的外层异步剩余时间限制，包含START后的复查及transport，不能进入send后重新给满一个总时限；底层原HTTP子限额仍保留。调度挂起不能提供物理硬实时保证，异常/取消不改变已承诺预算或发放第二个permit。

PREPARED→STARTED→SUCCEEDED/FAILED/UNKNOWN；PREPARED可在确定未发且任务结束时→FAILED（无usage）；STARTED不可回PREPARED。SUCCEEDED/FAILED不可换payload重开；UNKNOWN在本最小子集没有自动转成功或重试路径。业务结果状态和费用状态正交：SUCCEEDED+UNKNOWN费用、FAILED+REPORTED费用、UNKNOWN+RECONCILED账单均合法。

FINISH保存的result_json是规范业务draft（body/claims及原引用），不存原始provider envelope或隐藏推理。claim_id用UUIDv5(operation_id,claim ordinal)稳定派生，读取时校验result_sha及内部claim/citation一致性，不用重新执行uuid4映射。只有本次当前fence提交的已校验结果可进入SUCCEEDED；该中间结果按业务敏感数据RLS保护，不当日志或对外报告。未来finalize在实际read_evidence重新回读后，在task→run→operation→来源锁顺序下确认SUCCEEDED/hash/当前授权，再复用既有报告封存逻辑并同事务发布任务成功，报告仍唯一run。

授权线性化点是START事务最终检查及提交。撤权先赢则0请求；START先赢时，即使实际HTTP还没开始，也已进入不可安全重放窗口，后来的撤权/取消最多阻止后续调用和结果发布，不能保证召回已获发送permit的字节。HTTP前复查只缩小窗口，不声称消除它；旧进程若在最后检查后被操作系统挂起，再恢复仍可能迟发唯一请求，不能用DB fence远程撤销它。因此UNKNOWN归类不证明供应商收包时间已结束，hold及执行阻塞不得凭deadline释放。结束事务前再以clock_timestamp()检查lease，不能用长事务的now()让过期lease通过；数据库事务/网络均有有界时限。

## 5. 并发、晚响应、暂停与恢复

同task竞争由task锁和slot唯一键串行；同账户不同task在account锁下做额度比较并更新，无先读余额后异步加数。每个operation只有attempt1，接管lease不新增attempt。run.generation与fencing都不能作为新调用开关。旧worker的FINISH、状态/usage/预算写入和checkpoint均拒绝；不得让旧worker换用特权连接保存成功。

**晚响应最小策略是丢弃，不接纳：** 旧fence/过期lease/cancel/pause后返回的raw bytes不写tool_operations结果、不写report、不作为恢复收据；进程仅保留限时内存用于识别错误并随返回释放，日志只稳定ID/错误码。可把response hash作为不可信诊断提示交给当前所有者，但提示不改变状态/费用、不够恢复；D1不新增晚响应持久收件箱。若崩溃前没有有效FINISH，则仍UNKNOWN，即使某个旧进程声称看见成功也不采纳。放弃部分可用结果是此最小方案的明确取舍。

mark_model_operation_unknown是单独受限的**单调失败入口**：正常当前fence可标记其STARTED；对失联执行，仅task owner可在锁task/run/attempt后，证明attempt.network_deadline已过且原owner/fence不再有有效lease（或任务已停止、permit期限已过）时把STARTED→UNKNOWN。后者不要求复活旧run，不写成功、不转移产物、不释放预留；若run不再是current，不改当前新run，只冻结相关预算和旧operation。不得把这种负向清理权限复用于FINISH。新owner先接管同run时必须先读旧operation，原STARTED无论是否已到deadline都禁止发送；到期再归类UNKNOWN。

涉及模型操作的fail_expired_run不得直接将其当普通worker_lost重试：先保留/归类UNKNOWN及预留，再使本run可见reconciling（或保留先赢的cancelled/paused）。当前run的UNKNOWN禁止普通resume/重新Outbox派发；暂停后有SUCCEEDED结果可在新lease下重新授权复用，暂停后仍STARTED/UNKNOWN则resume拒绝。取消永远不释放模型hold。SUCCEEDED提交先于暂停时可暂停后复用；取消先于最终报告发布则不发布，即使operation已成功。最终报告已提交成功后，取消按既有不可取消语义拒绝。

结果落库与checkpoint不同事务：STARTED提交后任何无结果崩溃都阻塞；SUCCEEDED提交后checkpoint没提交，节点重放按slot读取同结果、重新授权/回读、0新增请求。报告和任务成功已提交但checkpoint没提交，由唯一run报告返回已有产物，不重新调用。中间SUCCEEDED并不自动意味着研究任务SUCCEEDED，费用核对也不等于结论已验证。

## 6. 金额、token上界与预算算法

所有金额以整数**微元人民币**（1 CNY=1000000 micro）存储，Python用Decimal解析配置/展示，不用float；单位/币种固定且不能在同账户混合。`pricing_version`是不可变配置hash身份，保存provider/model、有效期、最大非缓存输入价/输出价（每百万token的微元数）、每请求固定费用上界、provider输入/输出限制及其证据摘要、计费规则版本和已确认rounding。无有效价格、授权、有限额度或上界证明时默认disabled，不能用0价或无限额兜底。过期价格不启动新调用，不重估已STARTED的预留。

不采用“UTF-8字节=token”或未经验证的tokenizer计数。最小保守算法：`I_reserve=C_input`，即**供应商对该模型/endpoint已验证的单请求计费输入token上限**，涵盖消息/工具schema/包装开销；`O_reserve=max_tokens`，须有已验证的输出计费上限契约（thinking disabled也不自行推导隐藏token免费）。若只有总context上限且其覆盖全部计费输入已证实，可把整个context上限作I_reserve，宁可多预留；不减去输出以追求利用率。未验证供应商约束或有额外不受界费用则不开放发送，不能仅填一个猜测的C_input。D1不填写真实价格或context数值，不把历史S0当其证明。后续真实文档/本地合成测试验证算法，供应商付费验证仍需另行预算授权。

设R_in/R_out为整数“微元/百万token”的最高单价，F为每请求固定微元上界，则：

`C_reserve = ceil((I_reserve * R_in + O_reserve * R_out) / 1000000) + F`。

计算先用任意精度整数/Decimal或SQL NUMERIC，结果须在bigint范围内，否则发送前拒绝。缓存命中折扣不预扣，所有可计费类别计入上界；如计费逐项向上取整，改为对每项分别ceil并绑定pricing规则，不能少留。合成算例：I=1000、O=100、R_in=2000000、R_out=4000000、F=0时，预留2400微元=0.0024元；仅为公式验算，非DeepSeek价格或可用上限。

START锁住account和run_budget，逐项要求：requests_committed+1≤request_limit；input_tokens_committed+I≤input_limit；output_tokens_committed+O≤output_limit；held+settled+C≤cost_limit。两个层级全部通过再同事务增加计数及hold。请求和token计数代表**已承诺上界**，不是实测usage；START后永久单调增加，不因错误、取消、结算或新run退回，避免失败换实例或反复释放额度。成功读缓存结果不增加。旧GenerationBudget依然独立校验单次bytes/tokens，与上述持久额度取交集，不替代任何一层。

usage合法时仅存provider-reported tokens及按绑定price估算的reported_estimate；校验严格整数、非负、类别/合计关系及不超过已证明上界。缺失、坏usage、拒答、结构拒绝、HTTP错误、取消、UNKNOWN都不填零；未知字段保持NULL，原hold保留。合法usage让费用状态REPORTED，**不自动释放差额，不称actual_cost**；无usage是UNKNOWN费用，operation仍可SUCCEEDED。超上界usage触发blocked/breached诊断、保留hold，不接受虚假的已证明安全上界，也不截断为限额内值。

只有明确可信、完整匹配operation/账户/price的最终账单核对才能RECONCILED；还必须有受信执行监管记录证明原发送进程已经终止、不会再消费旧permit，且账单覆盖其全部可能发送/计费时间并已结算。仅kill确认不能证明未发送，仅到期不能证明无在途费用；两项证据缺一均保持hold。当前没有此核对能力时，RECONCILE_BILLING入口保持禁用，不能用手填金额代替证据。同事务hold减少原reserved、settled增加invoice，保存invoice_cost_micro与approval引用，差额恢复为费用可用额度；原请求/token承诺不退。账单若超reserve/总额度，照实记录并置账户及run预算breached/blocked，禁止新请求，不把超额吞掉或用CHECK迫使假记少付。账单只证明金额时不解决执行UNKNOWN；即使账单为0也不证明请求未执行。账户UNKNOWN阻塞不因billing核对自动解除。外部价格/供应商行为违约可能造成超实际预算，本设计只承诺在可信上界条件下不超卖预留，不能承诺第三方绝对不多计费。

## 7. UNKNOWN人工契约与审计

当前DeepSeek没有本项目已验证的幂等键或正向结果查询契约；不伪造remote查询endpoint，不凭404/503、零账单、无日志或“请求可能没发”重试。默认持久UNKNOWN并停止。人工resume、取消、提高预算或修改generation不是消除它的证据。

本最小内部流程不增加UI，不自动询问用户批准：受授权维护者准备结构化决定，绑定workspace/task/run/operation及version、plan/binding/payload/pricing摘要、证据摘要、decision、actor、原因、有效期。证据文件受控保留，不把账单、原始响应或key放events；审批行不可改，单次消费写consumed_at并追加不可变task event（仅ID、hash、稳定码）。失效、跨空间、错owner、错摘要、重复或过期决定均拒绝。默认仅两种决定：STOP_KEEP_HOLD（确认停留且保留hold）、RECONCILE_BILLING（真实账单核对，仅结算费用）。

二者均不能把UNKNOWN改SUCCEEDED/FAILED，不能产生新发送permit或解除执行阻塞；无可信核对方式时结论只能停止。若将来需要采纳正向结果或明确承担重复风险发起新task，须另立审查和明确授权契约，验证供应商证据/结果完整性/来源授权及未复用旧permit；不属于本实现自动出口。不能通过DB手改状态或删除台账实现“恢复”。

## 8. 实施分单元与兼容升级

| 后续候选单元（均未派发） | 最小交付/通过条件 |
| --- | --- |
| R1a schema与安全 | 0012迁移/ORM、受限角色和函数/触发器、RLS/复合FK/不变性/账户配置；真实新隔离PG中全部越权/状态/金额约束负测，旧deterministic仍默认。同步BASELINE_REVISION/readiness/配置示例；不启用模型graph |
| R1b单次协调与预算 | prepare/start/finish/unknown及账单最小核对、typed result/usage metadata、旧adapter外层durable wrapper和原bytes同一性、两个层级锁预算及真实PG竞争；原transport不增加重试，独立调用仍默认off |
| R1c崩溃验收 | 本地合成HTTP计数服务+真实子进程强退+新worker进程恢复，完成D1矩阵关键窗口；隔离PG实际fence/取消/撤权/hold查询，0真实付费/Redis/服务器。未通过不得接图 |
| G1后续单独设计/授权 | 审查以上结果后才设计research-model-v2的ID型状态、profile-plan-v2模型处理/费用确认、claim/resume/expiry/cancel/pause/publish门禁及旧图路由。新确认计划同时绑定模型配置及额度；旧确认不能沿用。真实供应商schema/价格/上界验证与付费额度另行授权；默认仍deterministic，部署另项 |

0012为加法迁移，旧task门禁默认false，不改旧报告、checkpoint、历史预算或回填旧操作。存在已有模型结果但无台账时不能补造SUCCEEDED，也不能恢复成“未调用”。旧应用严格schema guard会拒绝0012库，因此迁移是协调升级，不承诺旧0011二进制可直接回退；迁移前备份、停止新领取、确认无活动旧run，部署维护另行授权。回退仅停用新模型入口并运行匹配0012的deterministic版本，保留台账/hold；标记model_ledger_required的task不能降级走deterministic伪装模型完成，保持停止。不得自动downgrade/删表/重置UNKNOWN。D1没有迁移、数据库或部署操作。

## 9. 架构审查决定与实施约束

接受当前单task单slot、不采纳晚响应、受限NOLOGIN函数执行身份和保守预算预留的取舍，限定首次报告生成链。请求/token承诺及未核对费用不可因失败重置；UNKNOWN无自动发送出口。批准先实现R1a，R1b/R1c/G1仍须各自派发及验收；当前没有真实费用授权或服务器变更。

R1a起必须落实不可降级门禁：task/run一旦标记model_ledger_required，不能由旧research-v1、已有report发布/成功状态更新或直接SQL绕过台账。触发器须约束成功状态/报告写入与合法绑定操作，不只冻结输入；旧workflow应在来源采集/模型/对象等副作用之前明确拒绝尚未支持的标记任务或图版本。不得等G1启用后才补这些保护。旧未标记任务保持原行为；R1a测试只在隔离库建立标记场景，不开放产品模型激活入口。

必须明确Python规范JSON字节与数据库校验之间的表示契约，不能假设jsonb::text等于sort_keys/紧凑UTF-8 JSON。可保留受限规范字节并同时验证其解析值与JSONB一致、对原字节计算SHA；或实现经过跨语言向量验证的共同规范函数。绑定、价格、locator及结果的每类摘要分别说明来源，包含中文、emoji、转义、嵌套及键顺序负测。不得借序列化差异放弃数据库摘要/绑定验证。

R1a只暴露已完整实现并验证的安全入口。若START/FINISH等函数属于R1b，则本单元不创建可调用空实现、不开放DML替代路径、不声称协调器已完成。原有未标记任务不能读取或借用新账本；迁移/角色引导/BASELINE及文档必须一致，迁移失败事务回滚。后续实现不得为了绕过RLS递归、函数权限或锁竞争而给执行角色BYPASSRLS、表所有权或向cr_app授予角色成员资格。

## 10. R1a 实际实现边界（待独立验收）

本节为R1a交付时的历史边界，R1a后获独立限定PASS_WITH_FOLLOW_UP；当前源码与验证状态以第12–13节为准。

0012 已以冻结的版本 SQL 建立七表、ORM、复合 FK/FORCE RLS、身份及摘要绑定、延迟计数一致性和不可降级门禁；源码 readiness 精确要求0012。Python/PG共同canonical-json-v1使用UTF-8、C排序的键和紧凑整数JSON，跨语言实测向量见 [R1a记录](../validation/S3-MODEL-LEDGER-01-R1a.md)。payload全文不进入SQL，payload摘要仍依赖受信构建器，DB不能据此证明实际发送内容。

本阶段仅维护连接可插入授权、PREPARED操作及未消费审批。cr_app/executor仅SELECT；唯一SECURITY DEFINER函数为已实现的只读`cr_model_validate_budget`，不是prepare/start许可，不给FOR SHARE所需的UPDATE权限。START/FINISH/UNKNOWN/结算函数均不存在，不能调用空实现。阶段触发器主动拒绝所有UPDATE/DELETE、attempt/usage插入、post-PREPARED状态和审批消费；维护撤销同样尚未开放。第3–7节的合法状态转换、单步版本、两层额度预留/结算/撤销及监管核对属于后续单元，不能由当前零消费一致性负测代替。R1b需另行审查并替换这道封闭门禁，不能通过GUC或扩大角色权限绕过。

旧workflow在读取运行库schema后、读取settings与构造任何来源/模型/存储客户端之前，核对权威task/run标记及graph_version；运行中检查也拒绝标记/不支持图。缺少可见当前run按fencing拒绝。DB独立阻断标记任务与非research-v1图的报告/成功终态；没有合法SUCCEEDED操作可存在，因而本阶段一律拒绝。未标记research-v1继续原行为。本项不激活产品模型入口、不处理R1b/R1c/G1，不访问服务器/Redis/MinIO或付费接口，不自动部署。

## 11. R1b-R2 实际实现边界（历史，独立复审REVISE）

原0013协调器在独立审查中获REVISE；0014追加修复F1–F7，0012/0013不改。readiness精确要求0014；model-config-v2显式绑定所有公开生成/网络配置、prompt/schema摘要和结构预算，历史v1保持可读。正式入口仅允许同payload/config/binding，START同事务验证后在outer COMMIT确认时给原栈一次permit；commit未知不发。可信input_ceiling、实际max_tokens与每百万单价用NUMERIC/ceil计算，两层预算和attempt原子提交。

非空证据PREPARE封存并按ready/sha256-v1/active/hash/locator核验；执行和复用使用正式strict适配、真实read_evidence全部输入、封存引用元数据、UUIDv5稳定claim ID和结果摘要。FINISH/FAIL要求原attempt的owner/fence、有效当前lease/deadline、控制及授权；成功复用可使用同run的新有效lease，删除无显式lease的旧SQL签名。费用UNKNOWN与报告成功正交，坏缺usage为NULL且保留全部hold，超上界持久blocked/breached。保守UNKNOWN可清理deadline后失权/终止/旧run，不能覆盖当前新run或控制，不释放hold、不重发。

实际锁顺序固定user→membership→workspace→task→run→account→run budget→operation→attempt→usage→排序source/version/chunk→event序号；无多run发送入口。executor增加必要SELECT/锁列权限和RLS、证据INSERT及安全事件INSERT，无登录/角色成员/表所有权/BYPASSRLS。历史保护封闭删除、封存输入/attempt身份/预留更改、计数倒退和费用释放；维护身份仅可单向禁用账户并version+1。审批消费和账单核对/结算仍关闭，需要后续明确派发及可信证据。

开发35项契约、364项扩展回归的实际结果及失败修正见 [R1b-R2记录](../validation/S3-MODEL-LEDGER-01-R1b.md)，不代替独立验收。仍无R1c强退全矩阵、G1最终发布、模型graph/worker/API/Web激活、付费供应商或部署。HTTP前最后授权检查与发送之间仍有竞态，START后的不确定性保守保留hold。

## 12. R1b-R3 实际实现边界（待独立验收）

本节为开发交付时点，现已获架构独立限定PASS_WITH_FOLLOW_UP：294 passed、0 skipped/deselected，pytest/隔离PG停止均exit0；详见顶部独立验收链接。真实子进程崩溃仍待R1c，不据此启用模型图。

R2 独立扩展回归364 passed、1 deselected、0 skipped，额外复用探针2 failed，结论REVISE。R3仅修这两项P2：追加0015，冻结全部0012–0014；SQL六参数reuse先校验必填、JSON对象形状和封闭binding/config，再以IS DISTINCT FROM比较完整封存值，拒绝NULL绕过，不扩展签名或授权。Python reuse将显式lease.task/run与DB实际operation归属、封存binding及调用方binding核对，START/FINISH/FAIL同步修复同一归属根因。只读不可变归属查询不增加行锁；原owner/fence/deadline/控制及证据校验保持。UNKNOWN可信owner清理旧operation的保守权限不改。readiness精确要求0015，历史记录、hold和事件不变。

开发相关回归294 passed、0 skipped/deselected，含两个原独立probe、新增30项、全部R2契约、同owner/fence的不同task/run碰撞、正确同run新lease及0014→0015原子升级；pytest与隔离PG停止均exit0。正式wrapper合成HTTP成功准备后，正确/错误复用均无新增POST/attempt/预留。命令、首轮失败及证据见 [R1b记录R3章节](../validation/S3-MODEL-LEDGER-01-R1b.md)。这不是架构R3 PASS；无新增依赖、产品接入、R1c/G1、真实付费或部署，后续仍需独立验收及明确派发。

## 13. R1c-R1 实际验证边界（待独立验收）

仅新增测试目录的真实spawn worker/HTTP计数服务/恢复driver，不增加产品故障Hook或生产恢复入口；产品与0012–0015不变。M01一次、M02–M08各五次独立operation，barrier后真实os._exit(86)，新进程/engine/PG backend/owner/fence从PG重新授权。全部含非空封存合成证据、正式strict wrapper及真实read_evidence，loopback服务只记POST hash/count。M02/M07验证未提交写入及完整回滚；M03/M08在真实COMMIT后、应用确认前强退。测试仅注入原lease失效，deadline按真实PG时钟判定。

开发关键窗口36 passed，484.89秒；后续相关回归294 passed，140.66秒，均0 skipped/deselected、pytest/隔离PG停止exit0。START提交后恢复新增POST/attempt/预留均0，UNKNOWN保留完整两层hold/冻结，M08同run新lease回读后复用相同draft/hash/claim IDs，任务及报告尚未最终成功。命令、首轮helper失败及逐窗口证据见 [R1c记录](../validation/S3-MODEL-LEDGER-01-R1c.md)。本项待架构独立验收，不称已测真实LangGraph/checkpoint/最终发布；完整32项矩阵与广泛竞争留S4。无G1/真实供应商/费用释放/付费或部署，不新增基础设施门槛。

## 14. G1-D1 设计边界（2026-10-23）

最新：G1-D1已获架构[附实施约束设计通过](../validation/S3-MODEL-G1-D1-review.md)，仅设计审查，无G1运行时测试。下一项仅G1-A schema/consent；公开模型入口保持关闭，舍入与SQL adapter版本分派按独立审查落实。以下“等待审查”是交付时点历史。

G1-D1 的具体设计转入 [ADR-0015](0015-model-workflow-and-plan-consent.md)；本 ADR 的账本、不可降级和保守 UNKNOWN 决策仍是冻结前置条件。D1 只交付 `research-model-v2`、`profile-plan-v2`、原子确认、受限最终发布和兼容路由设计，不创建迁移、不启用 graph/worker/API/Web、不访问服务器或付费供应商。0012–0015 不得被 Python、GUC、扩大角色或普通 `persist_report` 绕过；G1 实现必须新增受限函数和独立审查。文档交付后停止本会话写入，等待架构明确派发。
