# S0 关键技术验证记录

日期：2026-10-19；完整补充回归：2026-10-20（Asia/Shanghai）。范围：只做技术验证，不实现主业务、不删减产品功能、不部署公网服务。

**后续更新：用户已选择 DeepSeek / deepseek-flash，预算不超过 3 元；真实内联 strict 工具输出连续 3 次通过，LLM 可用性缺口已在该适配器范围内补齐。** 普通 json_schema 不支持、原 $ref 失败及费用证据见 [DEEPSEEK_VALIDATION.md](DEEPSEEK_VALIDATION.md)。主业务仍待用户确认。

最新完整回归为 **63 passed / 1 skipped / 0 failed / 0 errors**，另有 1 条已知 Alembic 弃用提示。2026-10-20 已成功启动项目测试库并完成补跑，原自动审批阻碍本轮未再出现。DeepSeek 真实调用发生在 2026-10-19，本轮只离线核验捕获响应；5 项证据测试全部通过，没有新增付费请求。S0 限定技术门禁通过，不代表产品质量或发布门禁通过。

初次本地机制 44 passed / 1 skipped 的原始结果保存在 [历史目录](../spikes/s0/results/history/2026-10-20-before-full-regression)；单独模型适配器回归 31 passed / 1 skipped 也继续保留。跳过项始终是未启用的通用供应商 live 探针，不能改写为通过。

## 1. 可审查交付与原始证据

- 验证代码、固定数据与启动脚本：[spikes/s0](../spikes/s0)。
- 完整回归：[pytest.xml](../spikes/s0/results/pytest.xml)、[pytest.log](../spikes/s0/results/pytest.log)、[run.json](../spikes/s0/results/run.json)。run.json 包含逐项结果、跳过原因、安装版本、环境、锁文件/源码哈希。
- 最新完整回归实际时间：2026-10-20 08:16:23 至 08:20:08；pytest 用时 220.59 秒。不是性能基准，不据此承诺任务延迟。补跑摘要及原始模型证据/预算台账未变的哈希核验见 [s0-completion.json](../spikes/s0/results/s0-completion.json)。
- 检索逐查询、逐路线排名与指标：[retrieval.json](../spikes/s0/results/retrieval.json)。
- 补充可执行探针：[probe_namespace.py](../spikes/s0/probe_namespace.py) / [namespace.json](../spikes/s0/results/namespace.json)，[probe_restart.py](../spikes/s0/probe_restart.py) / [restart.json](../spikes/s0/results/restart.json)。这两个在完整回归之后单独运行，有各自脚本哈希。
- 迁移探针：[probe_migrations.py](../spikes/s0/probe_migrations.py) / [migrations.json](../spikes/s0/results/migrations.json)：真实空库执行 Alembic 与框架迁移，再次 upgrade 表清单不变。
- 原设计输入哈希：[original-documents.json](../spikes/s0/results/original-documents.json)。初始目录并不是 Git 仓库；2026-10-20 已存在用户初始化的 Git 仓库，本轮没有暂存、提交或重置已有改动。
- 代表场景：[scenarios.json](../spikes/s0/fixtures/scenarios.json)。六个场景是后续业务验收输入，明确标为尚未作为业务流程执行，不能算六个产品任务通过。

## 2. 有限文档审查

已阅读 README、PRD、ARCHITECTURE、AGENT_WORKFLOW、DATA_MODEL、EVALUATION、IMPLEMENTATION_PLAN。实际文件名是 IMPLEMENTATION_PLAN.md，未发现 IMPLEMENTATION.md；AGENT_WORKFLOW.md 的文件名没有反斜杠。不为此创建重复规格文档。

推荐技术栈、模块化单体、任务状态名、节点名、UNKNOWN 语义及“不把结构正确当作事实正确”等原则一致，未发现需要重写产品目标的冲突。只处理会影响实施的以下事项：

| 问题 | 实际阻碍 | 处理与状态 |
| --- | --- | --- |
| DATA_MODEL 建议 generation 使用命名空间隔离，而 resume 契约允许继续原检查点 | 新 thread 不继承状态；根图任意 checkpoint_ns 实测报 Subgraph not found | 已修正 DATA_MODEL / resume 说明：同 run 稳定 thread，generation 管理业务执行权；ADR-0002 |
| requirements.job_version_id 没有定义引用目标 | 迁移及跨空间外键无法统一实现 | 已明确它引用该 job.source_id 下的 source_versions.id，增加 job_id；不是另建未定义的 job_versions |
| 最小租约/fencing 与操作台账可能被实施顺序推迟到 S6 | S4 已接 Celery/工具，却可能缺少阻止并行恢复与盲重试的基础 | 已前置最小协调、checkpoint 写入隔离和 UNKNOWN 停止边界到 S4，S6 扩展矩阵 |
| PRD 允许私人资料处理需独立授权，S0 尚无供应商/预算，原计划将所有环境确认混在一起 | 无法开展真实模型兼容性试验；也不应为此阻止本地数据库试验 | 本地合成数据验证先做；真实模型保留门禁，部署账号留在对应阶段；ADR-0004 |

统一错误码、完整 OpenAPI、所有来源解析 schema 尚未展开，不是当前探针的阻碍；留给 S1-S2 按模块冻结，未无限扩展审查。

## 3. 实际环境

| 项目 | 初始/实测情况 |
| --- | --- |
| 项目 | 初始只有 docs；无 .git、无业务代码、无锁文件；2026-10-20 已有 Git 仓库及暂存/未暂存改动，本轮未初始化、提交、设置远程或推送 |
| OS | Windows 11 x64，10.0.26100 |
| Python / uv | Python 3.13.2，uv 0.11.14；独立 spikes/s0/.venv |
| Node / npm / Git | 24.21.0 / 11.19.0 / 2.49.0.windows.1；仅命令可用，Next.js 未安装/构建验证 |
| PostgreSQL / pgvector | 初始无 PATH 命令或服务；本轮项目内安装 16.14 / 0.8.2，实际 SELECT 查询确认 |
| 数据库配置 | SCRAM 密码、127.0.0.1:55432/cr_s0、fsync=on、synchronous_commit=on；配置在忽略的 .local/db.json |
| Redis | 原有系统服务运行，redis-server 报 5.0.14.1；127.0.0.1:6379 PING 返回 +PONG，仅只读探测 |
| Celery | 未安装或执行；Redis PING 不等于队列/任务投递验证 |
| Docker / WSL | 无 docker CLI；wsl 命令报告未安装 Linux 环境；未替用户安装系统功能 |
| 外部条件 | 未发现项目模型/Embedding/数据库环境配置或 .env；没有假定 GitHub token、OIDC、S3、域名、部署资源或付费授权已就绪 |
| 工具与网络 | PowerShell、Python、uv、Git 可执行；公开依赖及模型下载成功。EDB HEAD 可达；GitHub release API 403 限流、Celery 官方 FAQ 抓取 403，均不视为服务已验证 |

数据库二进制、数据、下载缓存和模型都在项目 `.local`；既有 Redis 未重启、清空或改配置。未上传私人资料，未对公网监听；模型仅下载公开权重并本地推理。最终交付时项目 PostgreSQL 已主动停止，保留数据，复现需先 start。

## 4. 实验、结果与决策

| 验证项 | 可执行测试 | 实际观察 | 失败/未验证及后续决策 |
| --- | --- | --- | --- |
| LangGraph + PostgreSQL Checkpointer | test_graph.py，22 项 | 20 个独立 thread 在副作用提交后、节点返回前 os._exit(86)，恢复时 prepare 各 1 次、effect 各 2 次、产物各 1 条；另验证 interrupt 前缀执行两次、新 thread 无旧状态 | 基础机制通过；未验证多个 worker、租约/fencing、旧图升级、数据库断电；生产前补矩阵 |
| 检查点命名空间 | probe_namespace.py | 稳定 thread 可读原结果；新 thread 空；任意 checkpoint_ns 报 Subgraph generation2 not found | 原文档假设不能照搬，已修正，ADR-0002 |
| 数据库持久性 | probe_restart.py | 2026-10-20 正常 stop/start 后 418 条 checkpoint、87 条历次测试产物及产物摘要一致；启动时间确实改变 | 通过的是正常重启；不是电源故障、备份恢复或高可用验证 |
| 外部操作未知结果 | test_remote.py，5 项，实际本地 HTTP | 无台账对照重放产生 2 次 POST；守卫版成功回查仅 1 次 POST；不可回查以及回查 404/503 均保持 UNKNOWN + 持久化 interrupt，不盲重试 | 本地协议模拟通过，每类 1 次；第三方幂等/回查一致性、网络丢包、人工核对未验证；不宣称 exactly-once |
| Structured Outputs + Pydantic | test_structured.py，12 通过、1 跳过；test_deepseek.py 与 test_deepseek_evidence.py，19 通过 | 本地夹具覆盖 schema、FastAPI 200/422、拒答/坏结构/截断；真实 DeepSeek 内联 strict 输出 3/3 通过，原生 json_schema 与 $ref 失败保留；本轮离线重核证据通过 | 真实调用见独立补测报告；仅该适配器/短合成 JD 已验证。真实拒答、长输入、任意 Schema 与事实基准仍未验证 |
| 结构与事实的边界 | 同上反例测试 | 捏造事实可过 schema，假引用被证据检查拒绝；真实“优先”被错标“必须”连引用存在性也能通过 | 必须保留语义/业务核对，不能用 schema 代替事实正确性 |
| PostgreSQL/pgvector 多语种混合检索 | test_retrieval.py，2 项 | jieba + simple tsvector/GIN、真实本地 384 维 Embedding、cosine 精确召回、RRF；三组各 6 查询，词法/向量/融合 Recall/MRR/nDCG@10 均 1.0；过滤排除另一空间及旧版本 | 小集合短查询、同人编写与标注、没有保留集，不代表完整评测达标；保留栈，S3 扩大数据和消融 |
| HNSW | 同上 | 强制 EXPLAIN 确认 HNSW index scan；iterative_scan 设置和过滤查询可执行 | 只做计划/执行冒烟；没有规模化 ANN 质量或性能结论 |
| 来源、版本、原文定位 | test_provenance.py，2 项，多组断言 | Markdown/代码、中文路径、emoji、CRLF、UTF-8 字节/Unicode 字符偏移、行号、合成 commit/符号经 JSONB 保留；切到新版本后旧引用仍解析；篡改定位/空间/原文被拒绝 | Markdown 与代码为合成快照；真实 GitHub commit、HTML/PDF/OCR/Tree-sitter、S3 保留/删除未验证；引用支持性也未验证 |
| 安装脚本复跑 | test_bootstrap.py，1 项 | 修复后对正在运行的环境重复 bootstrap，数据库启动时间不变，连接继续可用 | 真实发现的问题及修复见下节 |
| 验证表迁移 | probe_migrations.py | 从零表的专用新库应用 Alembic 0001_s0_probes 与 Checkpointer setup，形成 10 张表；二次执行无表清单变化 | 本轮后期出现 AGENTS.md 迁移要求后补齐，保持探针范围；不代表业务模型迁移已实现 |

### 实际失败与修复

1. 首次 pytest 收集失败：s0_probe 不在导入路径。补充 pytest pythonpath，并统一 `uv run --locked python -m pytest`。后续完整回归通过。
2. 对已有 prefix 再调用 micromamba create 尝试覆盖二进制，Windows 文件占用造成部分移除，数据库新连接失败并停止。数据目录没有被覆盖；保留中断目录，按 explicit lock 重建运行环境、恢复原库。bootstrap 现先检查 conda-meta/history，存在则仅核对包锁；部分环境报错且不删除。新增测试已实际通过。此问题是本轮脚本缺陷，不是 PostgreSQL/LangGraph 不兼容。
3. 该次 pytest 长回溯含本地随机测试库 DSN。已对留存 XML 脱敏、轮换随机密码；统一短回溯与结果脱敏。失败证据仍保留在 [boundaries.xml](../spikes/s0/results/boundaries.xml)：12 passed、1 skipped、7 errors，不能把它作为当前结果。先前成功批次保留 recovery-initial.xml、data-initial.xml。
4. jieba 0.42.1 首次导入在 Python 3.13 提示旧转义 SyntaxWarning；实际分词/检索通过，未升级或掩盖它。后续如更换分词器必须按相同基准重测并更新索引版本。
5. 初次真实 LLM 因缺少配置和授权未执行，保留历史 skip；后续用户指定 DeepSeek 和预算后补齐真实实验，见 [DEEPSEEK_VALIDATION.md](DEEPSEEK_VALIDATION.md)。未调用助手会话内部模型或读取其他应用凭据。
6. 最后回归另有一条 Alembic 配置 path_separator 的弃用提示，迁移测试通过；它未影响当前 Windows 路径解析，不当作功能失败或隐藏警告。

## 5. 固定版本与复现

| 层 | 已验证版本 |
| --- | --- |
| Python | 3.13.2；工程约束 ==3.13.*，当前复现优先 3.13.2 |
| LangGraph / checkpoint / postgres saver | 1.2.16 / 4.3.0 / 3.2.0 |
| psycopg / pool | 3.3.6 / 3.3.3 |
| FastAPI / Pydantic / httpx | 0.146.0 / 2.14.1 / 0.28.1 |
| SQLAlchemy / Alembic | 2.1.5 / 1.20.0，仅管理验证表迁移 |
| PostgreSQL / pgvector extension / Python client | 16.14 / 0.8.2 / 0.5.1（扩展与客户端版本不同，不能混写） |
| jieba / FastEmbed / ONNX Runtime | 0.42.1 / 0.9.0 / 1.31.0 |
| 本地模型 | paraphrase-multilingual-MiniLM-L12-v2，384 维，revision 与文件哈希见 embedding.lock.json |
| pytest | 9.1.1 |

全部传递依赖见 [uv.lock](../spikes/s0/uv.lock)；数据库二进制包见 [postgres-win-64.lock](../spikes/s0/postgres-win-64.lock)；模型见 [embedding.lock.json](../spikes/s0/embedding.lock.json)。Next.js/Celery/Redis 部署版本不在本轮伪造为“已验证锁定”。

启动、完整回归、停止、专用外部数据库和真实 LLM 的受控运行命令见[根 README](../README.md)。补充探针在数据库启动且已完成主测试初始化后运行：

```powershell
uv run --locked python probe_namespace.py
uv run --locked python probe_restart.py
uv run --locked python probe_migrations.py
```

## 6. 总门禁与下一步

初次结论是“本地基础技术路径可行，真实 LLM 阻碍已明确，S0 总门禁未通过”。后续真实 DeepSeek 补测已经补齐 LLM 可用性缺口，限定采用已验证的内联 strict 工具适配器；原生 json_schema 仍不支持。各轮结果独立保留，不将 skipped 转为 passed，不将小型检索实验当作产品发布门禁，也不默认外部身份或部署资源已配置。

模型处理方/别名和预算已明确，真实 strict schema/中文抽取与截断验证、已知/未知费用记录已补齐；2026-10-20 全量本地回归和三个独立探针通过，门禁为 `PASSED_S0_PROBES_WITH_DEEPSEEK_INLINE_STRICT_TOOL_ADAPTER`。进入 S1 仍须用户确认。不能将供应商别名称为已固定不可变模型权重，也不需要为了本地开发提前购买公网域名或服务器。

已写明具体任务与验收：[NEXT_STAGE.md](NEXT_STAGE.md)。当前停止在 S0 交付，不执行主业务实现。
