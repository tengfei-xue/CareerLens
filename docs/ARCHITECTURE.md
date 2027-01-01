# 系统架构与技术决策

当前进度与唯一实施路线见 [四阶段计划](IMPLEMENTATION_PLAN.md)。身份体系现已采用本地账号：密码摘要和恢复码摘要保存在 PostgreSQL，登录会话和验证码保存在 Redis，恢复码 HMAC 密钥保存在受控持久卷。旧 OIDC 章节仅保留为历史目标设计，不再代表部署要求。当前部署与密钥运维契约见 [DEPLOYMENT](DEPLOYMENT.md)。来源发布封存见 [ADR-0008](adr/0008-source-publication-seal.md)，合成资料研究计划见 [ADR-0011](adr/0011-synthetic-profile-research-plan.md)。

## 1. 推荐基线

采用模块化单体 API + 独立异步 worker。业务边界独立，但不在没有需求时拆成微服务。运行中的 Agent 不依赖浏览器连接；Web、任务执行、资料索引可以分别扩容。

| 层 | 推荐技术 | 职责与取舍 |
| --- | --- | --- |
| Web | Next.js、TypeScript | 工作台、任务进度、报告和来源并排查看；不承担 Agent 状态 |
| API | Python、FastAPI、Pydantic、SQLAlchemy、Alembic | 本地账号认证、业务接口、类型校验、事务及迁移 |
| 编排 | LangGraph StateGraph、PostgreSQL Checkpointer | 显式状态图、条件分支、执行检查点、人工中断 |
| 异步执行 | Celery + Redis | 任务调度与消费；数据库为最终任务状态来源 |
| 数据与检索 | PostgreSQL + pgvector | 事务、资料元数据、关键词索引、向量索引、关联模型 |
| 对象存储 | S3 兼容接口；仅复用服务器现有 MinIO 和既有 CR 桶 | 原始文件、解析快照、导出文件，私有桶与短期授权访问；不新建、替换或升级 MinIO |
| 采集解析 | httpx、GitHub API、PyMuPDF、Tree-sitter、Playwright | 按来源获取正文/代码；浏览器作为受限后备工具 |
| 模型接入 | 供应商适配层 + Pydantic 输出模型 | 分开研究模型、Embedding、Reranker；不绑定单一供应商 |
| 工具协议 | 内部 typed tool registry + MCP adapter | 本地工具和审查过的 MCP 工具共享授权与审计 |
| 观测评测 | Langfuse、OpenTelemetry、pytest | 模型及工具轨迹、脱敏指标、回归/故障测试 |
| 部署 | Docker Compose、Caddy、CI | TLS 入口、容器运行、迁移、健康检查和版本回滚 |

阶段 3 首个公开 Markdown 连接器使用 Python 标准库 `http.client/socket/ssl`，将公网 IP 校验与实际 TLS 连接绑定，不引入运行依赖；来源范围、限制和验证见 [PUBLIC_MARKDOWN](PUBLIC_MARKDOWN.md)。上表其余采集器仍为后续设计，不代表本工作包已实现。

具体软件版本不在未经兼容验证时猜定。启动实施时锁定 Python/Node、LangGraph/检查点包、PostgreSQL/pgvector、解析器和模型版本，提交锁文件与兼容性测试记录。

2026-10-19 的 S0 局部实测版本、失败与待验证项见 [S0_VALIDATION.md](S0_VALIDATION.md)；没有实测的组件不标记为已兼容。

### 为什么不是 MySQL + ES

MySQL + Elasticsearch 同样能承担业务和混合检索，没有能力上的否定。本方案推荐 PostgreSQL + pgvector 是因为任务、来源、引用、记忆和向量可以共享事务与权限模型，减少 MySQL 到 ES 的同步链路。若真实中文检索、复杂聚合或容量测试不达标，再由检索接口替换/接入 ES，不以预设结论代替评测。

PostgreSQL 原生全文检索不自动解决中文分词。推荐入库和查询使用同一固定版本中文分词器，保留英文标识符，将分词文本构建为 `simple` 配置的 tsvector；原文单独保存。与向量召回做 RRF 融合，再使用 Reranker。分词、代码标识符处理及过滤条件必须用固定集验证。

远程检索使用同一套模型配置解析规则。发布时先检查已有索引和重复来源，首批向量全部校验通过后才绑定实际维度，再生成对象清单和数据库索引标识。检索进程按工作区、适配器、模型、端点及参数解析已登记的维度，在发起查询前核对完整配置。

## 2. 组件图

```mermaid
flowchart TD
    U[浏览器] --> G[Caddy TLS]
    G --> W[Next.js Web]
    G --> A[FastAPI API / SSE]
    A --> K[持久恢复密钥卷]
    A --> P[(PostgreSQL + pgvector)]
    A --> O[(S3 对象存储)]
    P --> D[Outbox 派发器]
    D --> R[(Redis / Celery)]
    R --> RW[Research worker / LangGraph]
    R --> IW[Ingestion worker]
    RW --> P
    RW --> T[工具注册与授权层]
    T --> E[GitHub / 官方站点 / 审核过的 MCP]
    T --> B[隔离的浏览器采集进程]
    IW --> P
    IW --> O
    RW --> M[模型与 Embedding/Reranker 适配层]
    IW --> M
    RW --> L[脱敏轨迹 / Langfuse]
```

图中的 Outbox 派发器、研究任务恢复、岗位发现和学习刷新作为同一 Worker 服务中的独立周期运行，共享进程但故障隔离。浏览器会话使用 HttpOnly Cookie；生产环境由同源 HTTPS 反向代理保护 `__Host-` Cookie。账号恢复码依赖持久密钥环，不依赖 Redis 中可丢失的数据。

## 3. 模块职责

- identity：本地账号注册、登录、恢复码密钥环、HttpOnly 会话、用户空间授权、资料下载授权和额度。
- profile/jobs：用户确认的背景、岗位快照、结构化要求与修订。
- sources：连接器、抓取策略、文件校验、版本和刷新。
- ingestion：解析、分块、分词、Embedding、索引版本切换。
- retrieval：强制权限/版本过滤、关键词与向量召回、融合、重排。
- research：计划、LangGraph 节点、预算、匹配、报告、状态机。
- tools：参数 schema、授权、调用台账、错误分类、MCP 适配。
- memory：可确认记忆、冲突处理、过期和跨任务读取。
- scheduling：订阅检查、内容变更识别、受影响结论定位。
- evaluation：固定集、报告校验、离线实验、回归门禁。
- operations：Outbox、worker 租约、取消/恢复、指标和清理。

建议仓库目录：`apps/web`、`apps/api`、`apps/worker`、`packages/core`、`tests`、`evals`、`infra`、`docs`。API 与 worker 共用核心包，不复制业务逻辑。实际生成工程时再根据 Python 打包方式确定导入路径。

API 由 `cr_api.main` 装配应用、认证中间件和共享依赖。`http_errors.py` 统一注册异常映射。账号、隐私、模型设置、准备日程、个人资料、来源与保存资料、研究、运维、记忆和岗位发现各有独立路由。`job_discovery_routes.py` 的当前用户与工作区入口共用创建和查询逻辑，分别校验身份和写入来源。`memory_routes.py` 集中处理记忆存储异常。

设置页按选项卡加载模型、偏好和账户面板。外壳管理导航、未保存提示和保存反馈。模型编辑器按服务商和配置版本隔离草稿，地址或密钥变更时使旧探测请求失效。`model_provider_store.py` 用一条查询读取配置及凭据，供设置页、连接检测与执行端使用。配置写入与密钥轮换或删除共用一个事务，网络探测在写事务开始前完成。

### 岗位诊断与每日安排

- 首页任务概览在同一查询中返回可读报告总数 `report_count` 和最近三份报告。站内提醒按当前账号的任务状态和订阅开关生成，完成提醒只包含最近七天可读的报告。旧版 `reminders.results` 与 `notify_report_done` 写入时同步。
- 岗位匹配页通过 `GET /v1/diagnostics/aggregate?include_requirements=true` 一次读取分数、矩阵证据和要求摘要。省略参数时返回精简聚合。诊断只计入可练习要求。看板复用同一接口返回的岗位修订和要求，按修订匹配后显示。诊断快照仅与同一分组的最近一次记录去重，分数回落也会保留。
- `GET /v1/roles/board` 读取账号进度，`PUT` 在单个事务中校验并更新最多 500 个活动岗位。发现、看板与诊断只展示账号进度。旧版浏览器分组仅在当前账号已保存对应岗位、尚无账号进度、岗位为非平台来源的随机 UUID 时允许手动导入。退出登录会清理旧分组。切换到「已投递」只记录个人进度。
- `GET /v1/roles/insights` 仅统计当前账号未归档的岗位。投递后面试按已投递岗位中有复盘的岗位去重，录用按岗位去重。通过率按所有已出结果的轮次计算，录用计作通过。未通过原因来自用户选择。下一项练习按岗位和去除首尾空格、忽略大小写的内容分组，取最近一轮，按出现次数和日期降序展示最多三项，排除已写入日程的对应记录。看板按岗位读取最新可读报告链接，沿用任务概览的模型发布校验。
- `/v1/roles/{role_id}/reviews` 按面试日期倒序分页，每页 20 条。复盘编辑与删除使用独立的修订号。用户点击「加入每日安排」时，服务端先锁定岗位并检查复盘版本，再锁定日程，只将下一项练习写入关联岗位的手动条目，默认 30 分钟、中优先级、待排期。复盘 ID、岗位 ID 和练习文本共同确定条目标识。重复加入保留已有编辑，已移除的条目恢复原状态。删除复盘保留单独加入的练习。
- `POST /v1/preparation-schedule/diagnostic-gaps` 在当前账户和工作区内校验岗位、要求行号、内容摘要和当前缺口。批量加入和 `POST /v1/preparation-schedule/remove-items` 均使用日程修订号，在一个事务中写入。撤销携带上次写入返回的修订号和本次新增或恢复的条目 ID。
- `preparation_schedule_items.py` 负责练习身份、重复合并及移除后恢复。报告和诊断共享岗位 ID、要求摘要、练习类别组成的标识，旧条目兼容历史 UUID 和标题前缀。`preparation_schedule_service.py` 负责身份、版本和事务。`preparation_schedule.py` 计算排期，预览只读，确认时重新核对修订号和预览摘要。
- 首次排期使用账户偏好，后续沿用已确认的可用时间，用户可显式重新套用偏好。常用准备重点仅通过用户点击填入本次草案。日程使用原有 JSON 字段记录练习类型、手动关联岗位和移除前状态，500 条容量包含已移除记录。

## 4. 请求、事务与异步一致性

研究任务的创建、状态查询和兼容入口在 `tasks.py`。控制意图与恢复执行归 `task_control.py`，人工重试归 `task_retry.py`，租约与运行结束归 `run_leases.py`，异常扫描和收敛归 `task_recovery.py`。任务页优先采用服务端允许的操作，在确认时核对任务、运行和状态版本。

1. API 在同一事务中写入任务及 Outbox 事件，再返回任务 ID。
2. 派发器将 Outbox 投递到 Celery；发送后崩溃可能造成重复投递，这是设计预期。
3. worker 使用数据库租约、递增 fencing token 和状态版本抢占任务；重复消息不能并行推进同一运行。
4. 心跳续租先取得运行行锁，再用数据库实时时钟核对期限，只延长有效租约。报告发布、问题写入和结束运行在释放租约时再次检查有效期。写入事件、业务结果时校验 token，旧 worker 不得提交结果。检查点写入同样需要单运行协调；恢复者须确认旧执行停止或租约超时并通过代际隔离，不能只依靠 Celery task ID。
5. 对账服务发现长期未投递、排队无消费者或租约过期任务，重新派发或转入待核对状态。
6. Redis 丢失不丢失数据库中的任务；通过数据库对账重建队列。登录会话会要求用户重新登录，但恢复码 HMAC 密钥位于持久卷并随数据库备份，不会因 Redis 丢失而改变。
7. 暂停和取消先记录控制意图；安全点正常收敛，Worker 崩溃或租约过期后由 Dispatcher 独立扫描并确定性结束运行。结果不确定的模型调用进入 `reconciling`，禁止无依据重放。
8. 从迁移 0117 起，调度、领取、重试和运维统计通过 `cr_current_research_outbox` 读取当前恢复轮次的最新投递。旧消息保留在原表供审计和孤儿清理使用。Worker 的队列心跳和实例心跳使用独立的 Redis 过期键，任务结果按键轮询。

`research/delivery.py` 负责投递序号、过期扫描及追加投递。`research/events.py` 在调用方持有任务锁的事务内追加事件。方案创建、修订和补充回答共用待确认事件写入逻辑。`research/byok.py` 负责比对用户自带密钥方案的服务目标摘要。

准备草案保存创建时的隐私选择。读取已关闭背景引用的旧草案时，执行端和前端忽略历史匹配、自评和跳过提问标记，保留用户为当前草案填写的补充回答。原始快照及其校验摘要保留。关闭个人背景时，方案会标明个人证据不足，报告和面试练习跳过已保存的背景、经历及其匹配结果。关闭收藏引用时，检索排除当前用户收藏绑定的来源，仍可选择其他已发布资料。用户明确选择的基础方案只使用已发布资料，确认后开始执行，遇到待补充问题时按当前任务和运行编号恢复问答。

不宣称跨模型服务、MCP 与数据库存在分布式 exactly-once。业务幂等与操作回查是恢复的一部分，详见工作流。

## 5. 核心接口契约

| 接口 | 用途和约束 |
| --- | --- |
| `POST /v1/research-tasks` | 带 Idempotency-Key，返回 task_id；相同键不同参数返回冲突 |
| `GET /v1/research-tasks/{id}` | 状态、当前运行、预算、结果摘要 |
| `GET /v1/research-tasks/{id}/events` | SSE，按事件序号和 Last-Event-ID 续接，支持心跳和鉴权 |
| `POST /v1/research-tasks/{id}/pause` | 协作式安全暂停，不承诺立刻中止已发出的请求 |
| `POST /v1/research-tasks/{id}/cancel` | 取消请求，安全点停止并记录已产生结果 |
| `POST /v1/research-tasks/{id}/control` | F1当前已实现的暂停/取消入口；action与expected_version绑定，事务内核对归属和版本，成功204后重新读取状态；上列独立pause/cancel路径仍为目标设计，未实现 |
| `POST /v1/research-tasks/{id}/resume` | 校验状态版本；非终态在原 run/thread 继续检查点并更新业务执行代次；终态重试另建关联 run/thread |
| `POST /v1/approvals/{id}/decision` | 限任务所有者，绑定操作摘要与过期时间，决定不可重复消费 |
| `POST /v1/sources` | 注册来源；上传使用短期签名地址，完成后校验大小/类型/哈希 |
| `POST /v1/sources/{id}/refresh` | 新建来源版本及索引任务，不覆盖历史引用 |
| `GET /v1/reports/{id}` | 内容、结构化结论和引用，支持版本读取 |
| `POST /v1/reports/{id}/exports` | 异步导出，结果经授权下载 |
| `GET/PATCH /v1/memories/{id}` | 来源、有效时间、确认/修订；支持删除 |
| `POST /v1/account/deletion` | 确认后立即禁止访问，异步清理数据及衍生索引 |

API 使用统一错误码、request_id、分页与 OpenAPI。身份通过安全 HttpOnly Cookie 会话绑定到后端验证过的主体；SSE 不把访问令牌放进 URL。Cookie 写操作校验 Origin 与 Fetch Metadata，仅接受同源或回环开发来源，不提供任意跨域白名单。

## 6. 研究模式与 Agent 数量

默认一个 LangGraph 调度图，多节点分工，不将每个节点包装成独立自治 Agent。岗位分析、技术研究、面试材料共享数据和工具，但使用不同结果 schema 与预算。

允许图中并行研究互不依赖的子问题，限制并发并在汇总节点核对冲突。只有固定评测表明独立子 Agent 对质量或耗时有实际收益时，才引入受控子图：明确输入输出、最大深度和预算。多 Agent 是可验证的架构选择，不是默认卖点或永久禁用项。

## 7. 生产部署与安全

- 初始生产拓扑：Compose 启动 Web/API/worker/调度器，外部提供 PostgreSQL、Redis 和 S3 兼容对象存储。数据库可迁往托管服务，协议保持一致。此拓扑可上线但不是高可用集群，单机故障会中断服务。
- 只暴露 TLS 入口；数据库、Redis、对象管理端口不向公网开放。浏览器采集进程禁止连接内网、云元数据和服务管理端口。
- URL 每次解析与重定向重新检查 IP、协议和端口；限制响应大小、重定向、抓取时长和下载类型，防 DNS 重绑定。对 SSRF 的防御不仅在前端做。
- 仓库固定 commit 读取；不执行 hook、构建脚本或安装依赖；拒绝符号链接逃逸、归档路径穿越和超大仓库。
- 凭据由服务端密钥管理注入，私有连接 token 加密存储；客户端和模型上下文不接收系统密钥。
- 来源内容、源码注释、MCP 返回值均按不可信数据处理；不得更改系统授权规则。工具出口在代码层执行权限检查。
- Langfuse/日志默认脱敏，只传必要字段和引用 ID；原文采样需要明确配置和用户授权。观测系统故障不应丢业务状态。
- 本地与生产独立密钥；镜像版本固定、以非 root 运行、限制资源。CI 做依赖漏洞和凭据扫描，结果记录而不是直接宣称安全。
- 每日加密备份 PostgreSQL 与对象，分别验证一致恢复；上线前实测恢复和版本回滚。数据保留及删除见数据模型。

## 8. 实施前需要验证的决策

| 决策 | 验证方式 | 失败时处理 |
| --- | --- | --- |
| PostgreSQL 混合检索 | 中英文 JD、代码标识符和个人经历检索基准 | 调分词/切分；仍不满足则对比 ES，不盲目追加组件 |
| LangGraph 恢复接口 | 锁版本后模拟进程终止、审批恢复、检查点迁移 | 修正节点边界或版本，不以框架名称代替恢复测试 |
| 模型与 Embedding | 中文结构化输出、长源码、引用可靠性、费用测试 | 更换适配器配置，索引按模型版本重建 |
| 浏览器采集 | 来源站点授权、成功率、资源与安全检查 | 保留粘贴/上传入口；特定站点关闭自动抓取 |
| 本地账号与恢复密钥 | 注册、登录、恢复码跨 Redis 重启、密钥轮换与备份恢复测试 | 多 API 副本共享受控持久密钥卷；密钥与数据库一起备份 |
