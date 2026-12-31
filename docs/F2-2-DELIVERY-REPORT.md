# F2-2 — Minimum Runnable Single Job Diagnostic Vertical Slice Delivery Report

日期：2026-11-12。执行分支：codex/f2-2-single-job-diagnostic。

**A real Single Job Diagnostic Vertical Slice exists.**

这里的结论严格限定为：有受控本地 CLI，可以从原始 JD 和 Personal Facts，经真实抽取、持久化 Review 状态转换、显式确认、保守匹配、诊断/行动生成、Contract 与证据约束校验，写入 PostgreSQL，再由另一个 CLI 进程读回。没有把 Schema、手工中间对象或测试 fixture 当作产品能力。尚不是通用语义求职平台或最终 Web 产品。

## 1. 已实现的完整路径与模块归属

| 步骤 | 入口/实际执行路径 | 真实产物与边界 |
| --- | --- | --- |
| 用户入口 | python -m cr_core.diagnostic_cli | 本地受控 CLI；从环境取得 workspace/actor，不从材料接受身份或确认状态 |
| JD + Facts | submit input.json → DiagnosticInput | 单 JD，1–12 条用户事实；只允许 job/facts 顶层字段，拒绝注入 Requirement/Assessment/Diagnostic |
| 冻结输入 | submit_input → freeze_input | 规范化原文、稳定 job/fact ID、SHA-256 InputSnapshot；事实仅为自述，不认证能力 |
| Requirement | extract_requirements | 每条非空实质 JD 行生成候选、category、priority、extraction_status 和原文 char/line span；不确定分类保留 ambiguous；没有证据的强弱为 unspecified |
| Requirement Review | show → 可选 revise → review | show 返回快照和完整候选；revise 生成新 draft；review 将具体版本变为 reviewed；排除必须提供原因 |
| User Confirmation | confirm --digest | 仅 reviewed 可确认，数据库状态与事件被真实写入；不能直接提交 confirmed 对象 |
| Matching | execute → execute_persisted_diagnostic → _assessment_for → grounded_relation | 从冻结事实和 JD 原文产生 relation/support/evidence IDs/Unknown；只认有限、明确的个人实践语法 |
| Diagnostic | execute_diagnostic → DiagnosticReport | 逐要求 finding、headline、coverage、outcome 与 limitations；Unknown 是评估结果，不自动导致 blocked |
| Actions | _action_for | 从真实 Assessment 产生 0–5 条有 Requirement、Evidence Basis、原因、动作、完成材料的行动；按输入要求顺序展示，不宣称智能排序 |
| 校验 | DiagnosticReport + validate_grounding | 除 Schema/引用/派生字段外，重算事实绑定、Assessment 和 Actions，拒绝规则不支持的内容 |
| 保存 | cr_core.diagnostic_persistence | 同一事务保存结果、更新当前指针、记录 executed；失败回滚，不产生半份结果 |
| Readback | read session_id | 新进程按当前结果指针读取，重新 Contract/grounding 校验；重复 execute 回读既有结果 |

源码：packages/core/src/cr_core/diagnostic_cli.py、diagnostic_execution.py、diagnostic_grounding.py、diagnostic_persistence.py。F2-1 diagnostic.py 继续承担 Contract；没有把旧 research-report-v1 用作新结果容器。

## 2. Review 和失效机制

持久化状态是 draft → reviewed → confirmed → executed，另有数据库 reviews 表内 draft → reviewed → confirmed。每次状态转换与事件在同一事务中提交。

- show 展示当前 revision、review_digest、冻结材料、候选要求。用户据此调用 review 和 confirm；命令必须携带所查看版本的 digest。
- 服务在行锁下同时核对 digest、当前 snapshot、当前 revision、Review 状态；digest 相等本身不构成用户确认。
- 同 job_id 再 submit 相同输入是幂等操作；输入变化会生成新快照与新 draft revision，清空当前结果指针。
- revise 生成新 draft revision，清除旧确认；旧 Review/结果留在历史表。旧 digest 的 confirm/execute 拒绝。
- 可编辑 normalized_text/category/priority/decision/exclusion_reason。JD evidence 不可编辑；改写 normalized_text 会标记 ambiguous，避免把用户新文字当成 JD 证据。暂不提供对象级拆分命令；可把原始 JD 分行后重新 submit，重新抽取/确认。
- 同一确认重复执行返回已保存的 immutable result。新输入尚未生成结果时 read 报 diagnostic_result_not_found，不返回旧报告冒充当前结果。

CLI 是可信操作者的本地入口；环境变量身份不是公网认证。拥有本机凭据的人仍需可信，未引入 OIDC/多用户公开接口。

## 3. Semantic Safety 与 Unknown

- 无可确认的相关事实 → no_relevant_fact / absent，finding=evidence_gap；不推断“用户不会”。
- 阅读/学习/接触/课程/观看示例限定 → learning_or_exposure_only / insufficient；不能被同一事实中的其他实践词升级。
- 否定、他人经历、未来计划、不完整深度、复杂复合要求、年限/熟练度要求 → unclear_user_claim / insufficient 或 requirement_ambiguous。
- direct_practice_claim 仅是可回读的用户自述。它不代表外部验证能力、完全满足岗位或录用预测。
- 当前词法支持 Python/PostgreSQL/SQL/Java/TypeScript/JavaScript/Redis/Docker/Kubernetes/LangGraph/FastAPI/React/transactions/distributed systems/retrieval 等有限主题。未覆盖术语可能被保守归为 evidence gap；此时含义是“执行器没有确认可用对应材料”，不是事实不存在或用户无能力。
- 实践与要求都使用保守句式。例如 Python experience required + I built Python services in production 可以得到实践自述；复杂真实简历常进入 Unknown。这是明确的质量限制，不宣称通用 NLP。
- requirement_ambiguous 仍保留原文/Unknown，并优先生成澄清要求行动；不会默默补全 JD 含义。
- complete/partial/blocked 继续只反映覆盖与可用性。0 actions 合法；没有 accepted 要求才会因没有可用评估 blocked。抽取超过 40 条为 partial 并解释遗漏范围。

证据约束校验证明的是这套公开规则与本次冻结材料一致；不能证明自然语言真实语义，更不能证明个人能力。输入文本不作为工具/代码执行，也没有模型、外部网页或付费调用。

## 4. Persistence Strategy 和复用

复用 PostgreSQL、SQLAlchemy、Alembic、受限 cr_app、WorkspaceContext/workspace_session、事务 RLS、已有输入规范化和 F2-1 Contract。沿用既有 Memory 的独立 schema/version 模式。

新增 cr_diagnostic 五张表：input_snapshots、sessions、reviews、results、events。独立 Alembic head=diagnostic_0003；核心 public.alembic_version 仍是 0026_research_delivery。

- owner/workspace 过滤；同时通过 workspaces 可见性检查成员访问资格。
- 复合外键绑定 owner、session、snapshot、review revision 与当前结果。
- Review 必须从 draft 开始，只能依次 reviewed/confirmed；确认内容不可原地改写。
- snapshot、results、events 具备数据库不可变触发器，应用角色也没有历史 update/delete 权限。
- result 插入必须引用当前 confirmed Review，且结果内嵌 Review/InputSnapshot 与数据库冻结记录一致。
- 数据库 guard 保障状态和绑定，不代替应用层语义校验。数据库超级用户不属于应用权限边界。

未启用 Task/Run、Outbox、Celery、lease/fence/resume、Model Consent、Generation Ledger、Structured Model Output：本路径无外部模型、网络工具或异步副作用，短确定性处理在事务内完成，无需新队列和租约。旧 Research 的这些能力继续保持原样。没有为了“复用”改动旧 report 格式。

该执行器是确定性函数链，不是新增 Agent 工作流，因此没有新增 LangGraph 图或多 Agent；既有研究 Agent 仍使用原 LangGraph。没有新增依赖、基础设施或模型供应商。

## 5. 如何从真实输入运行

前提：已有项目 Python 环境；按既有本地开发流程在专用 CR 数据库完成 bootstrap；配置受限 CR_DATABASE_URL 和受控 CR_RESEARCH_WORKSPACE_ID / CR_RESEARCH_ACTOR_ID，身份必须已有有效 membership。迁移角色仅用于 bootstrap，不交给 CLI。Settings 还要求现有 CR_REDIS_URL 和 CR_S3_* 配置，但本诊断路径不会访问它们。

本轮在隔离 PostgreSQL 16.14 + pgvector 0.8.2、127.0.0.1:54341、受限 cr_app 下验收。未访问既有业务数据库。新增迁移由 scripts/bootstrap_database.py 自动应用，也可在已完成核心 bootstrap 后用 diagnostic-alembic.ini 升级。

原始 input.json 示例（仅合成材料；保存为 UTF-8）：

~~~json
{
  "job": {
    "job_id": "single-job-example",
    "title": "Backend Engineer",
    "text": "Python experience required\nPostgreSQL experience required"
  },
  "facts": [
    {"fact_id": "f1", "statement": "I built Python services in production", "evidence_status": "self_reported"},
    {"fact_id": "f2", "statement": "I read PostgreSQL tutorials", "evidence_status": "self_reported"}
  ]
}
~~~

按顺序运行；SESSION_ID 和 DIGEST 取自实际返回值，审查内容后再确认：

~~~powershell
uv run --locked python -m cr_core.diagnostic_cli submit input.json
uv run --locked python -m cr_core.diagnostic_cli show SESSION_ID
# 对照 snapshot/JD evidence 检查候选；需要修改时先 revise。
uv run --locked python -m cr_core.diagnostic_cli review SESSION_ID --digest DIGEST
uv run --locked python -m cr_core.diagnostic_cli confirm SESSION_ID --digest DIGEST
uv run --locked python -m cr_core.diagnostic_cli execute SESSION_ID --digest DIGEST
uv run --locked python -m cr_core.diagnostic_cli read SESSION_ID
~~~

可选修改文件示例：{"req-2":{"decision":"excluded","exclusion_reason":"用户确认该条不属于本次目标范围"}}。运行 revise SESSION_ID changes.json --digest DIGEST 后，重新 show/review/confirm，使用新 digest。修改 JD 或 facts 则保持 job_id，重新 submit；新快照不可沿用旧确认。

预期输出是 Python 的 direct_practice_claim 与 PostgreSQL 的 learning_or_exposure_only；后者生成有该 Requirement 和 JD/fact basis 的行动，不会声称已经具有 PostgreSQL 实践经验。

## 6. A–F 真实入口验收证据

验收实现：tests/test_diagnostic_cli_acceptance.py。只写原始 job/facts JSON 和用户修改指令，调用独立 CLI 子进程；从不构造 Requirement、Assessment、DiagnosticReport，不直接写 confirmed。每次命令超时 30 秒。PostgreSQL 使用真实迁移和真实受限角色。

最终合成数据库：cr_s1b2_test_a874ec3c3267。

| Case | 原始材料/操作 | 实际结果 |
| --- | --- | --- |
| A | Python experience required + I built Python services in production | direct_practice_claim；complete；0 actions；独立 read 与 execute 相同 |
| B | Python experience required + I read Python tutorials | learning_or_exposure_only / insufficient；complete；1 action |
| C | Python required + 无关 web pages 事实 | no_relevant_fact / absent；evidence_gap；complete；1 collect-personal-evidence action |
| D | Work with stakeholders + Python 事实 | ambiguous；requirement_ambiguous；complete；1 clarify-requirement action |
| E | A 确认执行后修改 priority，再修改原始个人事实 | 两种改动均创建新 draft；旧 confirm/execute 拒绝；旧结果不作当前 read；重新审查确认后可读回 revision 3 的 learning-only 结果 |
| F | Python + PostgreSQL 两条要求，各有明确实践自述 | 两项 direct_practice_claim；complete；actions=[]；独立 read 相同 |

这次验收真实留下 6 snapshots、5 sessions、7 reviews、7 results、28 events（含 7 次 confirmed）。A 的 session=1b7092dd-6449-4f9e-92ce-10766bfe972f；F 的 session=877fd414-c607-4d1c-bfb8-21dbd9531d4f。

完整本地原始材料、每个 CLI 命令和生成结果保存在忽略目录 .local/f2-2-runtime/cli-acceptance-final.json；SHA-256=d2e411689304e41997af9c3840587893f495b6475305cfb58aada635bcc90c79。无凭据写入报告或 Git。记录只证明本次合成案例，不替代更广泛真实 JD 的质量评测。

复现验收：配置 CR_DB_TEST_ADMIN_URL、CR_DB_TEST_APP_PASSWORD 指向专用测试集群，运行 uv run --locked python -m pytest tests/test_diagnostic_cli_acceptance.py -q -s。fixture 只创建合成数据库和有效受控身份，不生成中间业务结果。可设 CR_DIAGNOSTIC_ACCEPTANCE_EVIDENCE 为当前仓库 .local 内路径保存完整 transcript。

## 7. 验证与工程交付

- V1/V2：Contract + execution/safety + real PostgreSQL persistence 共 69 项通过。覆盖学习误升级、否定、他人经历、复杂要求、超上限、事实 ID 边界、证据绑定/行动篡改、状态跳过、owner 隔离、历史不可变、Review/输入失效。
- V4：上述 A–F 独立 CLI/PostgreSQL 验收通过；最终源码完整入口重验通过（104.93 秒），transcript 保存于 cli-acceptance-final.json；此前联合回归记录保留在 final-db-regression.log。
- 旧流程：数据库、研究 Task/Outbox/control race、历史迁移升级、Memory 共运行 162 项；首次 161 通过、1 失败，失败是 Celery 模块导入缺少 CR_DATABASE_URL/Redis/S3 配置。补齐隔离环境后单独重跑该项 1 passed（18.28 秒），未修改旧业务实现，也未降低断言。使用现有 Redis 的空逻辑库 14，未清空已有数据。首次失败日志保留。
- 固定仓库门禁：uv run --locked python scripts/ci_gate.py → PASS，含 Ruff、格式检查、825 offline passed / 1 skipped / 1062 deselected、Web 全量测试、TypeScript、生产构建及 diff 检查。跳过项是未配置真实本地 Embedding 模型，未宣称通过该模型验证。
- 既有 SQLAlchemy research_runs/research_tasks 循环 FK 排序 warning 保留，metadata 比对通过；不作为本轮无关重构目标。
- 治理门禁修正一处已确认误报：只允许已审阅的 apps/web/src/styles/tokens.css 作为设计变量文件，其他 tokens/credentials 路径仍拒绝；75 项治理测试通过。该规则只检查路径，不声称扫描了内容隐私。
- 所有独立任务定向测试后立即 Commit/Push。业务收口 SHA=a127051；报告另行 docs 提交。分支 codex/f2-2-single-job-diagnostic；未合并到用户原工作分支，原工作区已有改动未混入。

本地日志：.local/f2-2-runtime/final-gate.log、final-db-regression.log、worker-regression.log。无需把其中任何凭据配置放入 Git。

## 8. 未进入 F2-2 的能力与质量限制

没有新前端页面/视觉设计、完整 Career Platform、多岗位比较、简历上传解析、岗位采集、多 Agent、付费模型、通用 NLP 提取/匹配、向量证据搜索、长期计划/行动追踪、自动投递、Memory 自动选取/写入、外部技术证据研究、匹配分数或录用预测。

没有把既有 Research 的部署、外部来源或模型质量宣称为此次验收。没有验证公网身份系统或生产部署。受控 CLI 身份配置、有限语言语法与原始输入组织方式是明确前提；更广泛真实材料的召回与语义质量尚未评测。

F2-0/F2-1 的输入、引用、Unknown、outcome、Action 数量、Immutable Result 语义未被修改。当前新增的是可执行链路和状态/证据约束，不是继续扩展 Contract。完成 F2-2 后等待用户审查，不自动进入 F2-3 或继续新增功能。
