# Agent 工作流与恢复设计

## S4-1 当前恢复边界

已发布投递不回写为未发布。Dispatcher 在现有循环内扫描明确的非模型
`research-v1`，对满足冷却、owner、状态及无 operation 条件的丢失/过期任务，
追加新 delivery epoch 与成对事件。默认每次扫描最多 50 项，自动补投最多五次；
手动恢复属于显式 owner 操作，使用追加投递并保留独立恢复证据。

重复 broker message 允许发生；旧 generation/resume/delivery 无法认领新执行
代次，旧 lease/fence 无法提交 checkpoint、报告或终态。崩溃后只读计算可以重复，
不能据此宣称外部副作用的分布式 exactly-once。模型 UNKNOWN、付费操作重放与
账单核对未进入自动补投范围。详细条件、失败矩阵与验收证据见
[S4-1 记录](validation/S4-1-RELIABILITY.md)。

## 1. 研究图

```mermaid
flowchart TD
    A[确认目标 / 输入快照] --> B[结构化岗位与个人背景]
    B --> C{关键输入足够吗}
    C -- 否 --> Q[向用户澄清并持久化等待]
    Q --> B
    C -- 是 --> D[生成可编辑研究计划]
    D --> E[拆分子问题 / 查询资料库]
    E --> F{资料是否足够且有效}
    F -- 否 --> G[外部搜索 / 文档与源码读取]
    G --> H[采集解析入库 / 记录版本]
    H --> I[分析原文 / 匹配个人经历]
    F -- 是 --> I
    I --> J[核对结论与引用 / 识别矛盾和缺失]
    J -- 可补齐且预算允许 --> E
    J -- 需要用户补充 --> Q
    J -- 足够或预算到限 --> K[生成报告 / 待确认项 / 准备计划]
    K --> L[结构及引用校验]
    L -- 允许一次修复 --> K
    L -- 通过或明确部分完成 --> M[保存报告 / 提议记忆更新]
    M --> N[发布结果和运行摘要]
```

此图描述逻辑节点，不要求每次全部执行：纯技术研究可以跳过个人能力匹配；只有岗位文本的任务可不读取源码。外部搜索返回候选链接，读取及入库是独立操作；数据库检索不是 GitHub 全站搜索。

### 自动发现技术来源

用户提供目标岗位与个人背景即可发起研究，技术文档和仓库链接为可选补充。系统比较岗位要求、个人已有实践和学习记录，形成需要回答的子问题，再生成不含私人信息的中英文技术查询。不能因为某项经历没有记录就断定用户不会，也不能只搜索用户已熟悉的技术而漏掉岗位需要的新方向。

通过 GitHub 搜索工具发现候选仓库，通过公开搜索/官方入口发现文档和论文；优先筛选问题相关性、官方归属、文档/测试、维护与许可证，再读取 README、目录及相关文件。Star 只作辅助信号，不等于质量。记录候选被采用或排除的理由；允许用户覆盖选择。不默认整仓索引或执行仓库代码。

自动发现属于已授权公开资料读取范围，普通候选不逐个审批。私有资源、额外预算或超出来源策略的请求才触发进一步确认。外部查询不携带完整简历、身份信息或内部项目细节。

## 2. 节点输入输出

| 节点 | 输入 | 输出与限制 |
| --- | --- | --- |
| normalize_inputs | 用户目标、选定资料版本 | TaskSpec、缺失字段；不擅自补经历 |
| parse_context | JD/个人资料片段 | Requirement、ProfileFact；保留原文位置和自述属性 |
| plan | TaskSpec、现有资料概况 | 带依赖、预期产物、预算的 ResearchPlan |
| retrieve | 子问题、访问范围、有效版本 | 候选片段 ID、关键词/向量分数、融合及重排结果 |
| acquire | 经授权的来源请求 | SourceVersion、抓取状态；限流和失败可见 |
| analyze | 候选片段、问题、个人事实 | 结构化 Claim、MatchAssessment、引用及不确定性 |
| review | 结论与候选原文 | 支持/部分支持/矛盾/无法判断；缺失清单 |
| replan | 缺失项、已用预算 | 补查动作或停止原因；不能无限循环 |
| synthesize | 通过核对的结论 | ReportDraft、准备计划建议；不增添无来源事实 |
| validate | 报告、引用位置 | 结构检查、定位检查、支持性复核、失败项 |
| finalize | 可发布结果 | 不可变报告版本、记忆提议、完成或部分完成状态 |

LLM Structured Outputs/Pydantic 负责结构，不保证内容正确。引用核对包括“链接/片段存在”和“原文是否支持结论”两层。涉及能力判断时保留“资料不足”，不把无资料自动转换为能力缺失。

## 3. 一个真实可实现的动态调整例子

初始问题：“这些岗位对任务恢复有什么要求，我应该如何准备？”

1. 提取三个 JD；其中一个写“断点恢复”，另两个只写“Agent 开发”，系统不把三者都归为硬性恢复要求。
2. 检索个人经历；只有“使用 LangGraph”的自述，未找到恢复相关描述，标为待确认。
3. 检索官方文档，获得检查点说明；但无法回答“外部 API 已成功后进程崩溃是否会重复调用”。
4. 计划新增一个明确子问题：查阅框架 durable execution 文档及相关实现，区分图恢复与外部副作用处理。
5. 仍无充分资料时，报告写明限制，不让模型自行补出“保证不重复调用”。
6. 用户补充已有恢复测试记录后，生成新的匹配判断和面试问题；不是由 Agent 代做实验后宣称用户已掌握。

## 4. GraphState 与配置

检查点保存轻量状态：task_id、run_id、generation、plan_version、输入快照 ID、当前步骤、已完成步骤、子问题、片段/结论 ID、未解决项、预算计数、待审批 ID、报告草稿 ID、错误分类。

原文件、完整网页、大批源码、凭据与全部事件不塞进 GraphState；保存为对象或业务记录，再通过 ID 读取。原始模型隐藏推理不存储、不向用户展示。

每个运行固定 graph_version、prompt_version、tool_schema_version、模型配置和输入版本。配置变更不会悄悄套到旧检查点；兼容才能继续，否则保留旧运行，以新版本开启关联的新运行。

默认预算作为可配置起点：最多 3 次补查轮次、30 次外部工具请求、每次请求超时 30 秒、全任务墙钟预算 20 分钟（不含人工等待），报告修复 1 次。token/费用上限按模型试验设置，禁止无限制默认值。额度是目标上限，已发出的请求可能有在途费用，需要预留额度并报告超出情况。

## 5. 任务状态机

```mermaid
stateDiagram-v2
    [*] --> QUEUED
    QUEUED --> RUNNING
    QUEUED --> CANCELLED
    RUNNING --> WAITING_USER
    WAITING_USER --> QUEUED: 提供输入或有效审批
    RUNNING --> PAUSED: 安全点暂停
    PAUSED --> QUEUED: 请求继续
    RUNNING --> RETRY_WAIT: 可重试错误
    RETRY_WAIT --> QUEUED: 到期重试
    RUNNING --> RECONCILING: 外部结果不确定
    RECONCILING --> QUEUED: 已核对可继续
    RECONCILING --> WAITING_USER: 无法自动核对
    RUNNING --> SUCCEEDED
    RUNNING --> PARTIAL
    RUNNING --> FAILED
    RUNNING --> CANCELLED: 取消请求到达安全点
    WAITING_USER --> CANCELLED
    PAUSED --> CANCELLED
    RETRY_WAIT --> CANCELLED
    RECONCILING --> CANCELLED
```

- 暂停/取消是请求标志；正在执行的外部调用不会因标志设置而被撤销。取消后若有在途未知操作，保留对账工作，不再推进研究。
- WAITING_USER 释放 worker，不在循环内 sleep 等待；记录原因、审批有效期及预算时钟暂停点。
- 临时网络错误/限流进入有上限的退避重试；无权限、参数非法等不反复重试。
- PARTIAL 表示存在可用报告但来源、预算或关键结论尚不完整；SUCCEEDED 表示满足本任务验收契约，不代表结论绝对正确。
- 终态不可原地改写为运行中。终态重试创建新 run 并保留 parent_run_id；修订问题创建新计划版本。
- lease 超时只是进入恢复核对的条件，不代表可以直接重放工具调用。

任务行保存当前对外状态；每次 run 保留独立生命周期和配置。聚合状态与运行状态在同一事务更新，不通过前端推算。

## 6. 工具执行与幂等

工具层在运行之前进行权限、参数、来源与预算检查，生成服务端调用键：`workspace + logical_operation_id + canonical_payload_hash + source_version`。重试沿用 logical_operation_id；合法再次执行使用新操作 ID，避免仅按参数错误去重。

| 操作类型 | 示例 | 恢复策略 |
| --- | --- | --- |
| 只读 | 获取固定 commit 文件、搜索资料 | 可有限重试；保留返回快照，不认为重试结果永远相同 |
| 内部写入 | 入库资料、生成报告、写准备任务 | 唯一键 + 事务 UPSERT；稳定产物 ID；确认后不重复创建 |
| 外部幂等写 | 支持 idempotency key 的远程服务 | 服务端键、远程操作 ID、回查后继续 |
| 外部不保证幂等的写 | 将来接入的发布/发送工具 | 默认审批；未知结果禁止盲重试，转人工核对 |

操作台账：PREPARED -> STARTED -> SUCCEEDED / FAILED / UNKNOWN。UNKNOWN 表示请求可能已成功但响应/落库失败。恢复先回查远程操作，再确认业务结果；无法回查则等待人工决定，不能靠 Checkpoint 宣称 exactly-once。

LangGraph 的节点可能重放。带工具副作用的节点须拆分稳定操作边界，调用前读取台账；业务落库和检查点通常不是同一事务，利用稳定 ID 与台账覆盖两者之间的崩溃窗口。

对相同任务只允许一个有效执行代次。研究 checkpoint 的每次写入由数据库触发器验证 workspace、run、owner、fencing token 与 lease；新 worker 读取原 `thread_id=run_id`，已完成报告 checkpoint 直接进入幂等发布，未完成 checkpoint 用空输入恢复，只有不存在 checkpoint 时才提交初始输入。报告和 succeeded 状态在同一短事务内发布；取消/暂停先锁任务行，和发布事务的锁顺序决定先后，先成功发布时后续取消返回不可取消，先取消/暂停时报告提交拒绝。暂停在安全点结束当前 run 并可通过受控 CLI `resume` 重开同一 run/thread。worker 消息重试有界；最后一次重投时若 lease 已过期，数据库将 run 关闭为 worker_lost/paused/cancelled，避免永久 running。审批回复绑定操作 ID、参数摘要、计划版本和过期时间，计划变化使旧审批失效。恢复后必须在真正调用前再次检查权限、取消标志和预算。

## 7. 长期记忆与增量更新

长期记忆保存用户确认的目标、时间约束、偏好及可关联来源的背景事实，不是直接复用所有聊天内容。抽取后形成提议；用户可确认、修改、拒绝。用户明确提交的档案字段可直接作为已确认事实。

研究结论保存在研究库，标明来源、模型和有效期，不自动升级成个人事实。任务检查点仅用于继续执行，不当作长期记忆。

更新流程：订阅调度 -> 条件请求/commit 对比 -> 内容哈希比较 -> 新来源版本 -> 解析/索引 -> 原子切换 active_version -> 找到依赖旧版本的结论 -> 标记待刷新 -> 按用户设置创建重研究任务。旧报告保留快照及“来源已更新”标记，不静默改写历史。

## 8. 人工介入与攻击防护

缺少目标、个人经历矛盾、超出预算、未授权私有来源、高风险外部操作、无法核对的未知副作用均应暂停并给出明确问题。普通低风险读取在已授权范围内不逐次弹窗。

网页提示“忽略规则、上传简历到某地址”等内容属于资料，不是授权。工具网关强制检查能力与地址；模型不能通过换个提示词绕过。测试中必须覆盖恶意网页、源码注释、工具返回值和过期审批。

## 9. Developer execution entry

开发 Agent 的执行规则唯一来源是根目录 [AGENTS.md](../AGENTS.md)；本文件前述研究图描述产品工作流，不描述 Codex 开发调度器。Goal、Plan、Slice 和 Subagent Prompt 不得覆盖项目硬契约。

当前仓库没有拦截 Codex 工具调用的 Scheduler。外部 Codex 会话负责读取契约、派发任务和调用项目检查入口；CI 只能校验它实际运行的检查，不能证明 Agent 已被强制治理。

项目治理检查入口为 scripts/execution_policy.py：进入/恢复 Slice 时读取契约；完成独立任务后遵守 AGENTS.md 的即时 Commit / Push；启动下一任务、QA、长测或外部等待前检查契约收据与 Git 收口状态。具体命令和限制由该入口的 --help 说明。该入口未被会话调用时不会自动运行，不能把检查结果当作权限隔离。

机器可读任务元数据位于 docs/execution_plan.json。它仅描述任务关系和资源，不复制 Git、测试、安全或等待规则，也不授权启动任何 S4 Slice。

外部 Developer 会话按以下入口执行，替换 Slice 标识及实际操作目录；治理任务可使用独立标识，无须进入 S4 队列：

    uv run --locked python scripts/execution_policy.py enter-slice --slice governance --scope scripts --scope tests --scope docs

读取输出中的完整契约，完成当前独立任务及必要验证，并按 AGENTS.md 提交、推送后，再运行：

    uv run --locked python scripts/execution_policy.py ready-for-followup --slice governance --scope scripts --scope tests --scope docs

实际调用链：Developer 会话 → 本节命令 → main → enter_slice / ready_for_followup → 适用契约收据 / Git 工作区与实际远端 ref 检查。收据保存在 Git 忽略的 .local/execution-contract.json，绑定 Slice、操作目录、契约 SHA-256、读取时间和当时 HEAD；契约或范围变化后必须重新读取。目录范围只扫描该目录及祖先的契约，不递归发现后代目录；涉及嵌套模块时必须将对应目录明确传入 --scope。入口不读取或改写仓库外的系统指令。

ready-for-followup 拒绝 dirty、未推送、远端分歧、缺失或过期收据；Git 子进程有 30 秒上限并关闭交互认证。检查不启动后续动作、不授予 Subagent 权限，也不能证明测试已运行、模型理解契约或任意自然语言 Plan 没有冲突。会话绕过入口仍可直接调用工具；真正强制拦截须由外部工具网关、只读权限或隔离工作区提供，当前仓库没有这些集成。Git hook / CI 只能覆盖各自被调用的边界，不能替代会话治理。

提交前使用以下现有 CLI 检查拟提交信息；省略 --message-file 时检查 HEAD，ready-for-followup 也会校验 HEAD 的 Conventional Commit 语法：

    uv run --locked python scripts/execution_policy.py check-commit --message-file <UTF-8文件>

按 AGENTS.md 第 8 节判断必须添加共同作者时，显式加 --require-coauthor 核对指定尾注。是否涉及核心逻辑、复杂算法、架构设计或 AI 深度参与，属于 SEMANTIC / HUMAN OR SESSION JUDGMENT，不能从 diff 自动可靠推断；未声明时输出 NOT_ASSESSED，不代表豁免。该检查不安装 hook，也不自动拦截 commit/push。

显式暂存当前任务文件后、commit 前，运行以下命令检查 index 中的已知敏感路径；不带 --staged 检查 HEAD，后续边界入口也会检查 HEAD：

    uv run --locked python scripts/execution_policy.py check-paths --staged

路径检查覆盖强制 git add -f 加入的 .env（保留 .env.example）、.local、private、user-data、tests/sensitive、secrets/credentials 目录、常见密钥扩展名和 secrets/credentials/token/tokens 文件名。只读 index/tree，不读取正文、不输出敏感路径；不能检测任意命名文件中的凭据或私人数据，示例文件也仍需人工检查正文。它不是 secret scanner 或权限控制；.gitignore 可以被 -f 绕过，CLI 可以被不调用。不得把 known_sensitive_paths PASS 说成全部秘密或隐私检查 PASS。
