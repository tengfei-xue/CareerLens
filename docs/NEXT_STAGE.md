# 下一项：阶段 3 的第一条公开资料研究任务

## 2026-11-04 最新：S3 Final Exit PASS

`FINAL-REAL-SERVICE-JOINT-01` 的原始业务执行提交为 `2676032`，原始业务联合 pytest 保持 `rc=1`；hydration 修复为 `c181782`，CDP/进程树修复及 same-run Web/API/Browser 回读提交为 `2854ac8`。QA-1 已确认该回读 PASS，QA-2 已按原始 Tasklist/Exit Contract 判定 **S3 Final Exit PASS**；没有以 readback 冒充新的业务 run，也没有重跑模型、采集、Celery/Worker、MinIO 业务写或迁移。

最终证据索引与非阻断 follow-up 见 [阶段 3 Exit Matrix](validation/S3-STAGE3-EXIT-MATRIX.md#s3-final-joint-01-final-evidence)；下文 2026-10-24 及更早段落保留为历史派发记录。

## 2026-10-24最新：G1-B 架构独立验收通过，准备交接 G1-C

G1-B 提交 `e84a20822adbfe2601cd847e5e09d02ba1236111` 已获架构独立结论 **PASS_WITH_FOLLOW_UP**，详见 [G1-B 独立验收](validation/S3-MODEL-G1-B-review.md)。独立验证为 `61 passed`、`402 passed`，均使用新建随机 loopback PostgreSQL，数据库停止 exit0；Ruff、format、Alembic 唯一 head `0020_model_graph_adapter` 和 diff check 通过。

下一项为 **G1-C recovery/finalize**：仅实现并验证 `research-model-v2` 的 checkpoint 恢复、Celery redelivery/fail-expired、来源回读和受限最终发布。必须覆盖子进程强退、真实隔离 PostgreSQL、checkpoint 版本/归属/fencing、STARTED/UNKNOWN/SUCCEEDED 路由、0 重发、0 额外 attempt、hold 不误退、报告/claims/citations 原子性及发布后 checkpoint 失败的只读恢复路径。G1-C 不接真实付费额度、不改变 0012–0020 历史迁移、不提前开启 G1-D API/Web 或部署。

交接后由 develop-S3-9 获得本单元唯一写入权；开发完成测试、Commit、Push 后必须停止写入，更新现有交接文档并归还架构独立验收。

## 2026-10-24最新：G1-B 收尾（开发自验，待独立验收）

基线 `f8d1a8955c4f4e03706f482f440671408c7dbe81`（`feat(model): 实现v2图状态与证据封存适配器`）。本轮只修改 `0020_model_graph_adapter.sql`、`model_v2.py`、`test_model_v2.py`、新增 `test_model_graph_adapter.py`，并同步 `test_models.py`、`test_model_ledger_entrypoints.py` 两项 G1-B 基线断言；未改 0012–0019、AGENTS.md 用户差异或既有 consent 测试。

实现与修复：
- `model_v2.py` 的 checkpoint 错误码改为正式闭集（37 项，覆盖 generation/model_http/ledger_coordinator/v2/ADR-0015/workflow gate），未知错误码统一 `model_checkpoint_incompatible`。
- 0020 首次合法 seal 的阻断缺陷已修：`INSERT ... ON CONFLICT DO NOTHING` 后用 `FOUND` 区分本次新建并插入全部 items；已存在 seal 比较完整 scope/manifest/items，冲突为 `23505`，幂等返回旧 id。
- 0020 增加 source scope 双向唯一匹配 items、重复 scope 拒绝、未确认 source 拒绝；URL 校验不再硬编码仓库/substr，改为从实际 `sources.canonical_uri` 取 repository/path、结合 `source_versions.commit_sha` 动态拼出候选 raw URL 与 `input_snapshot.plan.content.source_urls` 比对。
- 0020 以 0017 原 `cr_model_consent_consistent()` 为基线保留全部检查，仅把 confirmed 分支 `operation_count<>0` 收紧为“最多一个且必须是当前 task/run、`report.generate.v1`、`PREPARED`、adapter/config/evidence 与 seal 完整绑定、无 attempt/usage 的 operation”；不完整或第二个 operation 均 `23514`。

实际验证（全部经 `.local/profile-plan-db-tests.py` 新建随机 loopback PostgreSQL）：
- `tests/test_model_v2.py`：52 passed，exit 0。
- `tests/test_model_graph_adapter.py`：9 passed，1 warning，11.94 秒，pytest exit 0、PG stop_exit 0；证据 `.local/profile-plan-tests-20261024-150948/`。
- `tests/test_model_v2.py` + consent/r1/r2 + ledger_coordinator + ledger_set_checks：393 passed，5 warnings，83.11 秒，pytest exit 0、PG stop_exit 0；证据 `.local/profile-plan-tests-20261024-151015/`。
- `tests/test_model_ledger_entrypoints.py` + `tests/test_models.py` 同步断言后：31 passed，1 warning，10.57 秒，pytest exit 0、PG stop_exit 0；证据 `.local/profile-plan-tests-20261024-152816/`。
- 全量 `tests`（deselect 既有 Celery 子进程项）：**1290 passed、3 failed、1 skipped、1 deselected，740.61 秒**，pytest exit 1、PG stop_exit 0；证据 `.local/profile-plan-tests-20261024-151338/`、`.local/g1-b-full-combination.xml`。失败为 `test_model_ledger_entrypoints` 与 `test_models` 两项 G1-B 基线断言遗漏（已在上述定点修复）及 `test_source_response.py::test_cli_rechecks_complete_response_without_partial_stdout` 的既有 fake engine 缺 `connect` 问题；后者非本单元引入，未修改，**不声称全量通过**。
- 失败启动保留：`-k` 被命令层拆分导致 `no tests ran`（exit 4、PG stop 0）的 `.local/profile-plan-tests-20261024-145555/`、`145610/`；`-k not_celery_worker_subprocess` 全量被 deselect（1293 deselected、exit 5、PG stop 0）的 `145625/`。这些均不是通过证据。

静态检查：`ruff check`、`ruff format --check` 对 5 个改动 Python 文件通过；`git diff --check` exit 0（仅 CRLF 提示）；`alembic heads` 唯一 `0020_model_graph_adapter`。

未完成与边界：G1-B 尚未独立验收；G1-C 恢复/发布、G1-D API/Web、真实模型 HTTP/付费、部署、服务器/既有 Redis/MinIO/IAM 均未开始；`test_source_response` 的 fake engine 失败留作未解决项；不修改 0012–0019 或 AGENTS.md。

阶段 2 已有限收口：工程环境、工作空间/来源模型、RLS 和发布封存；证据见 [收口记录](STAGE2_CLOSURE_VALIDATION.md)。唯一主路线见 [四阶段计划](IMPLEMENTATION_PLAN.md)，S0–S8 仅为历史工作包。

## 当前工作包状态

2026-10-24最新：G1-A-U2-D3-R1 已由指导独立验收通过。提交 `e2c52a5ad61679c27596210f3894d4cab2c65430` 后，新的隔离 loopback PostgreSQL 完整组合为 739 passed、1 deselected、0 failed/skipped，204.88 秒，pytest/PG stop 均 exit0；Ruff、format、Alembic 单 head 与 diff check 通过。G1-A 当前为 PASS_WITH_FOLLOW_UP。

下一单项为 G1-B：实现 `research-model-v2` / `model-checkpoint-v2` 的 ID-only graph/ledger adapter、固定 commit Markdown 证据封存和 `profile-report-payload-v2` 严格 adapter/版本分派。仅使用隔离 PostgreSQL、合成 HTTP 和合成配置；G1-C 恢复/发布、G1-D API/Web、真实模型/付费/部署不提前开始。

2026-10-24最新：G1-A-U2-D3开发自验完成、待架构独立验收。只追加0019集合式`cr_model_ledger_consistent`并同步精确head，D3-R1仅给末尾两个flags查询增加owner可见范围谓词；同workspace跨owner缺陷已用0018独立探针证明先于0019存在。目标集69 passed，完整组合739 passed、1 deselected、0 skipped，pytest/PG stop均exit0；详见[D3验证](validation/S3-MODEL-G1-A-U2-D3.md)。这不是独立PASS，公开模型入口、发送及G1-B/C/D继续关闭，候选seal/publish编号后移到0020/0021且未实现。

2026-10-23最新独立复审：`678b85c`窗口修复的R2正式及原10+2探针通过，但两次完整组合均716 passed、1 failed、1 deselected、0 skipped；共享账户竞争测试55P03锁超时而预期54000。定点原竞争单例及4个微秒/末端探针5 passed不能替代整组合；仍[REVISE，下一项仅诊断根因并提方案](validation/S3-MODEL-G1-A-U2-review.md)，不改0012–0018/产品/正式断言/超时，不开启G1-B/C/D或公开模型入口。各新PG stop均0，下文开发715为自验时点。

2026-10-23最新：U2-R2开发自验完成、待架构独立验收。只追加0018恢复consent窗口不得扩张权威账户窗口，确认入口与提交末端deadline guard同时校验，head/readiness同步；原2窗口探针由2 failed转为2 passed，目标U2 318 passed，完整组合715 passed、1 deselected、0 skipped，均pytest/PG stop exit0。详见[U2-R2验证](validation/S3-MODEL-G1-A.md#2026-10-23g1-a-u2-r2-开发验证待独立验收)。这不是独立PASS；公开模型入口、发送及G1-B/C/D继续关闭，开发停写待审。

2026-10-23最新：U2-R1在`b879e25`独立706 passed、1 deselected、0 skipped，原10失败已修；但新SQL账户窗口包含探针2 failed，总体仍[REVISE及R2限定任务](validation/S3-MODEL-G1-A-U2-review.md)。下一项只追加0018恢复计划起止时间不得扩张维护授权窗口及必要head/readiness/正式测试，0012–0017冻结；公开模型入口和G1-B/C/D仍关闭，开发完成停写后再审。各次新PG均正常停止。

2026-10-23 U2-R1开发验证完成、待架构独立验收：新增0017闭合validator、稳定授权人锁序、决定事件/Outbox完整绑定、提交末端有效期和head/role readiness。原独立10探针现10 passed；目标U2正式309 passed，原474组合474 passed、1 deselected、0 skipped，均pytest/PG stop exit0。详见[U2-R1验证](validation/S3-MODEL-G1-A.md#2026-10-23g1-a-u2-r1-开发验证待独立验收)。公开模型入口、发送及G1-B/C/D仍关闭。

2026-10-23 U2-R1派发时（历史）：U2在`e75ea0c`独立结论 **REVISE**，见 [审查及U2-R1任务](validation/S3-MODEL-G1-A-U2-review.md)。架构真实隔离PG组合474 passed、1 deselected、0 skipped；新增10契约探针全部failed，pytest1/PG stop0，不能因旧回归通过判定验收。下一项仅修SQL NULL、撤权竞争、决定事件/Outbox反向完整性、严格时间与head/角色readiness，追加0017并补正式负测；0012–0016冻结，开发交付后停写再审。公开模型入口与G1-B/C/D继续关闭，下面“待独立验收”为历史交付时点。

2026-10-23 U2开发验证完成、待架构独立验收：内部v2 plan创建/读取/修订/决定、`model_run_consents`、受限consent executor、v3完整config校验、原子预算/标志/事件/唯一Outbox及v2 owner/执行门禁均已实现。真实目标U2 87 passed；指定组合回归474 passed、1 deselected、0 skipped，pytest/隔离PG停止exit0。详见[U2验证记录](validation/S3-MODEL-G1-A.md#2026-10-23g1-a-u2-开发验证待独立验收)。公开模型入口与G1-B/C/D仍关闭，等待架构审查后再派发；不能把开发结果当独立PASS。

2026-10-23 U2派发时状态（历史）：当前单项为[G1-A-U2内部受限持久确认](validation/S3-MODEL-G1-A.md)，由develop-S3-7在架构明确交权后实现并真实隔离PG验证；范围含迁移/ORM/角色/readiness、原子确认与拒绝、owner/RLS/不可降级、回滚与并发。U1独立PASS保持；当时U2尚未交付，G1整体未完成，公开执行入口仍关闭。本轮正常Push恢复成功，任务提交`7080330`与远端SHA独立核对一致，先前U1/审查记录也已送达；下面TLS/未知状态保留各自历史时点。

2026-10-23最新：G1-A-U1内部v2 schema/consent纯函数在`8edc9ac`获架构限定 **PASS**，见 [U1独立审查](validation/S3-MODEL-G1-A-U1-review.md)。独立实际Ruff check/format/diff check均exit0，指定pytest **150 passed、0 skipped/deselected，1.10秒，exit0**；开发150项JUnit另记。严格schema、完整v2摘要、原价hash、双ceiling与`ceil_total_v1`预留符合本单元契约。G1-A其余迁移/RLS/受限确认/预算/Outbox/回滚仍待独立派发，G1-B/C/D与公开模型入口均未开始；本地U1 commit因Schannel TLS失败尚未确认Push，不能把`ahead 1`当远端成功。

2026-10-23最新：G1-D1在`e0b6905`获架构[附约束设计通过](validation/S3-MODEL-G1-D1-review.md)，仅静态设计审查，未运行产品测试。下一项G1-A schema/consent：新增受限v2确认及原子预算/标志/Outbox、owner与不可降级门禁；真实模型图/发布恢复就绪前默认入口关闭。舍入沿用ceil_total_v1，新adapter后续覆盖SQL版本限制，不改0012–0015。下文“设计待审”为交付时点历史。

2026-10-23最新独立结论：R1c在`92fb356`获 **PASS_WITH_FOLLOW_UP**，架构实际36 passed、0 skipped/deselected、529.53秒，pytest/新PG停止exit0；见 [独立验收](validation/S3-MODEL-LEDGER-01-R1c-review.md)。R1b及最小崩溃收口项通过，尚非模型图/checkpoint/最终发布通过。下一项仅S3-MODEL-G1-D1设计：research-model-v2、profile-plan-v2模型处理及费用确认、授权/Outbox/受限发布与恢复；设计交审后再实现，不付费或部署。下文“待独立验收/下一项R1c”为交付时点历史。

2026-10-23 G1-D1设计交付见 [ADR-0015](adr/0015-model-workflow-and-plan-consent.md) 和 [验证记录](validation/S3-MODEL-G1-D1.md)：仅设计 `research-model-v2`、`profile-plan-v2`、原子确认、UNKNOWN/lease/fence 恢复、受限最终发布及兼容路由；没有源码、迁移、测试、服务器、Redis/MinIO/IAM、模型或付费变更。文档提交后停止写入并交回架构独立审查，未获新派发前不实现 G1。

2026-10-23最新开发交付：R1c-R1最小真实强退窗口36 passed（M01一次、M02–M08各五次）、后续相关回归294 passed，均0 skipped/deselected、pytest/隔离PG停止exit0；见 [R1c开发验证](validation/S3-MODEL-LEDGER-01-R1c.md)。仅新增测试，未改产品或0012–0015迁移。新进程按PG状态首次发送/保守UNKNOWN/重授权复用，START提交后恢复均无新增POST/attempt/预留。当前下一步为架构独立R1c验收；本段不是独立PASS，不自启正式模型接入/G1、付费或部署。下段“下一项R1c”为本轮派发前状态。

2026-10-23最新：R1b-R3在`c953df6`获架构独立 **PASS_WITH_FOLLOW_UP**，实际294 passed、0 skipped/deselected，289.22秒，pytest/临时PG停止均exit0，包含原两个失败probe、新增归属/NULL负测及R2全部契约；详见 [独立验收](validation/S3-MODEL-LEDGER-01-R1b-review.md)。0012–0014冻结，仅追加0015。下一项由新develop-S3-5执行R1c最小关键窗口真实强退/新进程恢复，不以本项替代；不新增基础设施，不启用G1/付费/部署。

此前R1b独立149旧回归通过/10契约失败，R2独立364 passed/1 deselected/0 skipped及额外2 failed，均曾REVISE；R3修复后的结论以上段为准。开发迭代与失败事实见 [开发验证](validation/S3-MODEL-LEDGER-01-R1b.md)。账单结算、最终报告发布和模型graph/worker接入仍关闭，下文“下一项R1b”等为历史派发状态。S3只按四项收口：R1b及最小崩溃、正式模型接入与确认、用户明确新额度的真实验证、Web到报告联合成功及基本恢复；通过即进入S4。完整故障矩阵和检索评测放S4，服务器部署不是S3额外门槛。

公开固定 commit Markdown → 受限读取 → 本地快照 → 确定性分块 → 可验证定位的代码与离线验证已完成，见 [PUBLIC_MARKDOWN](PUBLIC_MARKDOWN.md)。已修复 chunked 正文总超时并接入 [S3/数据库受控来源发布](SOURCE_PUBLICATION.md)、[关键词检索与证据回读](KEYWORD_RETRIEVAL.md)和混合检索。2026-10-22 S3-LIVE-SOURCE-02 已在服务器主机网络一次性验证进程真实取得固定commit README的6395字节/5块，全部定位/错误引用拒绝与Windows离线回读通过，独立结论 [PASS_WITH_FOLLOW_UP](validation/S3-LIVE-SOURCE-02.md)。早先R1的read_failure/186项合成回归仍为历史证据；Windows直连及CR桥接网络仍受阻，未把主机网络验证当作已部署worker公网链通过。

持久化研究图、状态、checkpoint 和引用报告已有真实 PostgreSQL/cr_app、锁定本地 ONNX 权重及隔离 Redis/Celery 环境的合成资料成功路径记录；确定性报告只复制已核验原文，不代表模型研究综合。同会话 S3-DB-VALIDATE-01-R3 已完成 `108 passed, 1 deselected, 0 skipped`，包含 checkpoint DELETE fencing 拒绝后三表保留，已解除旧 runtime BLOCKED；适用工作树/blob 与未在纯 HEAD 重跑的边界见 [交接记录](DEVELOPMENT_HANDOFF.md)。

S3-OUTBOX-01-R3 已在服务器真实完成 API → PostgreSQL Outbox → Redis `6379/8` → Celery worker → API/DB `failed/model_unavailable`，架构师独立复核 PASS_WITH_FOLLOW_UP。幂等、Origin 拒绝、RLS、发布/领取及失败后租约释放有实测；未配置模型、未抓取公网、未生成报告。本轮 S3 只读桶检查不代表对象业务权限链通过。证据、当前运行入口、备份和受 schema guard 保护的回退方案见 [服务器命令与恢复记录](validation/S3-OUTBOX-01-R3-server-commands.md)。

S3-PUBLIC-INPUT-01 已接入受控任务 API/Web 的 1–3 个固定 commit Markdown URL 输入，worker 先受限采集与发布，再按任务绑定的 source_version IDs 检索。Web 工作台已有提交、状态轮询和报告/引用展示代码；服务器本轮保留旧 Web，未做任务交互联验。真实公网 → MinIO → worker 来源发布与成功报告链、真实模型研究和完整检索质量仍待验收，不能把本轮失败路径当作这些项目通过。

## 具体范围

2026-10-22 S3-EXISTING-MINIO-INTEGRITY-01 已获用户接受的摘要绑定契约并完成实现，独立真实PostgreSQL/cr_app回归263 passed、1 deselected、0 skipped；复用现有MinIO/桶和临时受限STS身份，在新合成库完成真实发布、两版本回读及替换检测，结论 [PASS_WITH_FOLLOW_UP](validation/S3-EXISTING-MINIO-INTEGRITY-01-review.md)。历史“MinIO未验收”须区分：临时受限身份的真实对象链已通过，持久worker身份、0011运行库迁移和应用部署仍未完成；真实公网/模型/API-Web-worker成功研究链依旧未通过。下一单元先核对当前部署并准备最小授权/迁移/发布/恢复方案，不更换共享MinIO或新建桶。

用户随后明确**部署方案保留，暂不实施**；[部署准备](validation/S3-EXISTING-MINIO-DEPLOY-01.md)不是当前执行任务。下一开发单元由develop-S3-4实现正式研究报告模型适配及证据门禁的离线闭环，架构师负责设计/派发/审查和独立验收；不继续代替开发编写产品实现，不自动续用S0预算或发起付费调用。

S3-MODEL-REPORT-01 R1现已完成独立协议、strict内联schema、真实单次HTTP transport及证据受限映射；开发限定回归及架构师独立复验均84 passed，独立结论 [PASS_WITH_FOLLOW_UP](validation/S3-MODEL-REPORT-01-review.md)。未连接graph/worker，未执行真实付费模型调用；持久STARTED/UNKNOWN/费用边界必须先于可恢复工作流启用。下一项S3-MODEL-LEDGER-01 D1先设计持久台账/预算和恢复矩阵，再由架构师审查后派实现。MinIO仅复用服务器现有实例及既有CR桶，不另建、替换或升级；临时受限身份真实对象链已通过的结论不撤回，持久部署仍保留。

S3-MODEL-LEDGER-01 D1的 [ADR-0014](adr/0014-durable-model-operation-ledger.md) 与 [32项故障/竞争矩阵](validation/S3-MODEL-LEDGER-01.md) 已获架构师 [附约束设计通过](validation/S3-MODEL-LEDGER-01-review.md)。R1a已完成0012/schema/ORM、角色/RLS/绑定/拒绝门禁及旧workflow前置拒绝；2026-10-23架构师独立291 passed、1 deselected、0 skipped，限定 [PASS_WITH_FOLLOW_UP](validation/S3-MODEL-LEDGER-01-R1a-review.md)。这不是可发送的协调器：运行身份对新表只读、唯一验证函数不发permit，post-PREPARED/消费/结算/维护撤销更新均封闭。下一项R1b实现持久单次协调和原子预算；R1c/G1继续单独派发验收。真实计费上界/价格未核验时默认禁用；UNKNOWN只停止，无自动重发。后续新图/模型处理与费用计划确认另项G1，旧deterministic不切换，部署保持暂缓。

MinIO约束已落实到默认开发入口：只复用服务器现有实例与既有CR桶，移除独立service/profile/镜像及自动建桶，`--external-storage`保留兼容，缺配置直接失败；本次仅本地9项回归，未连接服务器，见 [修正记录](validation/EXISTING-MINIO-ONLY.md)。

实现受控本地公开资料研究：用户提交问题及少量明确公开 URL（优先官方技术文档/公开 JD），系统获取真实快照、保存版本/定位 chunk、空间内检索，执行持久化 LangGraph 任务，生成带引用与不确定项的结构化报告；Web 展示提交、进度/失败、报告和证据回跳。

S3-PROFILE-PLAN-01 已在本地实现个人事实和一份粘贴岗位描述、可编辑持久研究计划、版本/摘要确认或拒绝，并将确认版交给已有研究执行链。验证使用合成输入；这只交付阶段 3 最小计划流程，不等于个人能力评估正确性或真实模型综合已验收。设计边界见 [ADR-0011](adr/0011-synthetic-profile-research-plan.md)。真实模型研究、公网来源、MinIO 业务权限及真实 API/Web/worker 联合成功链仍待验；私人文件/多用户前仍须满足下述授权与上传依赖。

只落地本链需要的 task/run、事件、Outbox、最小操作台账、报告/引用等模型和迁移，不一次建完全部 DATA_MODEL。真实 worker 引入时即有最小租约/fencing 与 checkpoint 写入协调，重复消息不能并行提交；未知工具结果按 ADR-0002 停止/回查，网络/模型调用不占长数据库事务。

不做私人简历上传、完整 OIDC、多岗位、长期记忆、订阅、完整运维平台或公网发布。受控本地入口使用管理初始化主体/空间，不信任客户端任意 actor/workspace；开放多用户前再接 OIDC/应用鉴权。公开内容也按空间隔离，不提前做跨空间去重。

## 验收标准

1. 一次真实公开输入完成采集 → 快照/解析/分块 → 检索 → 持久化图 → 报告 → Web，展示来源时间、版本、哈希和准确 locator。新解析建新版本，旧报告仍引用旧封存内容。
2. 关键结论关联真实 chunk/原文引句，支持性失败可见；资料不足输出未知，不编造经历。至少一种 HTML/Markdown 真实解析器通过定位测试；限制 URL 抓取，拒绝私网/跳转越权和任意代码执行。
3. 重复投递、worker 中断恢复、旧 worker 提交、来源/模型超时、超预算、无证据路径有自动化测试；产物幂等，UNKNOWN 不盲重试，错误对用户可解释。
4. 模型适配遵守 ADR-0005；真实模型端到端验证前明确本项供应商/限额授权。默认回归的测试替身明确标注，未运行真实链时如实记录，不能冒充验收。
5. 跨 workspace 检索和报告读取拒绝；现有 DB/RLS/封存竞争、API/worker 诊断和 S0 recovery 全部回归；保持锁文件和启动可复现。
6. 合成个人资料/单份 JD、计划编辑与确认后关联执行的最小闭环已实现，并完成开发本地验证与架构师独立回归。真实私人资料、多用户身份以及真实外部成功研究链不在此次验收范围内。

## 后续依赖

OIDC 在多用户/私人内容前完成；上传在私人文件输入前完成；CI 在共享协作/正式发布前接入；完整监控按阶段 4 的真实运行需求建设。阶段 3 仍需基本脱敏日志、进度、预算、失败和取消边界。

阶段 4 在阶段 3 已要求的个人资料/JD 与研究计划最小闭环上，扩展完整个人/岗位能力、多岗位、动态补查、面试材料/持续规划、记忆订阅、完整故障矩阵、导出/移动端、观测、TLS/备份/删除/负载/回滚。最终需求没有缩减。完整拒答/长输入/事实基准、100 查询检索集及恢复竞争矩阵仍依 EVALUATION 验收。
