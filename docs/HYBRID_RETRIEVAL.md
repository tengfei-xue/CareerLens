# 阶段 3：pgvector 持久化与最小融合检索

> 当前状态（2026-12-14）：`0071_siliconflow_embeddings` 曾把向量列固定为 `vector(4096)`；`0092_dimension_free_embeddings` 改为不定长 `vector`。`ck_embedding_model_dimension` 只要求 `dimension` 在 1..16000 且等于 `config_json.dimension`，触发器 `embeddings_dimension_guard` 拒绝与模型登记维度不一致的向量，consent readiness 同步检查这三项。混合检索 SQL 使用 `CAST(:vector AS vector)` 和精确余弦距离，没有固定维度的 ANN 索引；模型注册、发布与回读校验都使用模型配置中的维度。下方 384 维说明是历史实现记录。

范围是受控本地公开 Markdown 来源链。复用已验收的采集、快照、分块、定位、关键词与证据回读；本轮新增 [离线本地 Embedding](LOCAL_EMBEDDING.md)、向量发布和精确 cosine/RRF。没有 Agent 图、Web、OIDC、私有上传、Reranker、HNSW 调优或完整评测平台。

## 新迁移与绑定

旧模型只有 tokenized_text/tsvector，不能保存向量、模型身份或封存完整性，因此新增 `0006_chunk_embeddings`，不改旧迁移：

- `embedding_models`：workspace + 配置 ID 复合主键、维度和完整配置 JSON。配置 ID 是 `embedding-v1:<SHA256>`，覆盖模型名/revision、文件哈希、tokenizer、运行库、输入窗口/聚合策略；维度固定 384。模型配置不可改写。
- `source_versions.embedding_model_id`：可空；workspace + 模型 ID 外键，绑定该版本的模型配置。旧 none/keyword 版本保持 NULL。新混合版本使用 `markdown-hybrid-v1:<SHA256>`，指纹覆盖原采集/commit/分块/分词、完整模型配置和融合策略；数据库约束要求混合前缀和非空模型绑定一致。
- `chunk_embeddings`：workspace + chunk ID + 模型 ID 主键、version ID、`vector(384)`、窗口 locator/token_count JSON。复合外键同时绑定 chunk 所属空间/版本，以及 version 所属空间/模型；不能把别的版本或模型的向量挂过来。拒绝零向量；pgvector 本身拒绝错误维度和非有限值。

两张新表均 ENABLE + FORCE RLS，沿用有效 workspace/actor/成员边界。cr_app 只获模型 SELECT/INSERT、向量 SELECT/INSERT/DELETE；不获模型 UPDATE/DELETE 或向量 UPDATE。向量 INSERT/DELETE 复用父版本行锁/封存检查，发布后禁止追加/删除；模型和向量内容由触发器保护。ready 的新混合版本必须至少有 chunk 且每个 chunk 有配置相符的向量，数据库也拒绝空/不完整索引发布。

新增 384 维专用结构是当前已验证模型的最小范围，不混放不同维度，不提前建设通用模型平台。未来维度变化需要明确新迁移/索引布局，不能只改配置绕过约束。

## 构建、封存与失败

`publish_bundle(..., embedding=LocalEmbedding(model_dir))` 扩展现有入口，默认不传仍发布关键词版本。先重新验证 bundle，短事务验证 cr_app/成员/来源/重复配置；之后在事务外生成全部窗口及向量，再执行既有条件对象写入/回读。新 manifest 保存模型与融合完整配置；raw/bundle 不变，窗口追踪保存在向量行。

发布事务沿用来源锁：注册/比对模型配置、创建 indexing 版本、写原始 chunk/关键词和向量、逐项回读核验向量/窗口和完整 chunk 集合，才置 ready 并切换 active。推理与对象 I/O 均不占用 DB 连接；测试逐次检查单连接池 checkedout=0。

重复构建同配置复用 ready 版本并验证既有 DB/对象，不重新推理、写对象或激活历史版本。新模型/输入/索引配置生成新版本，旧 unindexed、keyword 及 hybrid 的封存数据保留。推理/向量格式失败在写对象前拒绝；向量入库、ready、激活或 commit 失败整体回滚/保留既有提交未知策略，保留已暂存候选，不删除/覆盖封存原文。旧 active 和历史证据保持。没有分布式 exactly-once 或自动孤儿清理承诺。

## 精确检索与输出

`search_hybrid(engine, identity, query, backend, top_k=10)` 先用现有 workspace_session 确认主体和所请求的精确模型配置已注册，然后归还连接并生成查询向量。输入同时满足关键词约束（1–512 字符、最多 64 词项）与 Embedding 约束（非空白、含特殊 token 最多 128）；超限明确拒绝。

两路候选在**同一 SQL 语句快照**下，从受 RLS 保护且显式限定 workspace、source=active、active_version、version=ready/published、模型配置和混合版本的集合产生；这些条件均在各自 LIMIT 10 前生效。关键词继续 simple/GIN 和 OR，向量使用 pgvector `<=>` 精确 cosine，暂不建 ANN 索引。关键词单独入口也支持新混合版本的关键词，旧 keyword 版本仍可检索；hybrid 只检索具有所请求完整模型绑定的版本，不把 keyword-only 假装为混合索引。

对同 chunk 两路排名去重，以 `sum(1/(60+rank))` 做 RRF。排序依 RRF 降序、source/version UUID、ordinal、chunk UUID；每路同分也使用相同稳定次序。返回固定 source/version/chunk、原文/locator、关键词分数、cosine 距离、两路 rank 和 RRF 分数。向量候选无需关键词命中；无语义阈值，小集合中即使无关键词也可能返回最近邻。融合分数不是概率、置信度或引用支持性。

top_k 1–20，沿用 [完整响应 2 MiB 边界](KEYWORD_RETRIEVAL.md)，不截断正文/locator；CLI 使用二进制 stdout/stderr 写已校验 ASCII 字节，避免 Windows 文本模式将末尾 LF 扩成 CRLF 后突破字节边界，已有专门回归。证据入口允许读取完整混合命中（忽略排名字段），仍先授权，再在事务外恢复该固定版本对象、核验配置/哈希/定位，最后再次授权；历史引用不跟随 active 指针。旧 none 和关键词对象格式继续兼容。

模型目录缺失/哈希错误、配置不可用、推理/向量查询失败均明确错误，不降级为关键词后伪称混合成功。客户端可另行显式调用关键词命令，但本入口不会静默替换结果。

## 受控本地使用

沿用 SOURCE_PUBLICATION 的受限 `CR_DATABASE_URL`、`CR_IMPORT_ACTOR_ID`、`CR_IMPORT_WORKSPACE_ID` 和现有业务 S3 Settings；身份/模型目录来自可信操作者配置，不从来源内容或模型输出取得。

应用 readiness 精确要求新 revision。已有授权数据库应在受控维护流程中使用既有迁移账号执行 `uv run --locked alembic upgrade head` 和 `uv run --locked alembic check` 后启动匹配应用；不要用 cr_app 迁移，不自动运行在未知业务库。本轮仅升级新建随机合成测试库，没有修改宿主服务或既有 .env。

```sh
uv run --locked python -m cr_core.sources.import_cli .local/markdown/<run_dir> --embedding-model-dir .local/embedding-model
uv run --locked python -m cr_core.sources.search_cli hybrid "数据库事务恢复" --model-dir .local/embedding-model --top-k 5
# 将 hits 中一条对象保存在忽略目录后：
uv run --locked python -m cr_core.sources.search_cli evidence .local/hybrid-retrieval/reference.json
```

所有测试默认不访问公网/付费模型。真实本地模型测试需显式 `CR_LOCAL_EMBEDDING_DIR`，缺失时明确 skipped/UNVERIFIED；绝不自动下载。正式适配器/SQL 不导入 spikes。

## 本轮验证（2026-10-21）

```sh
uv run --locked pytest tests/test_source_hybrid.py tests/test_source_embedding.py tests/test_source_response.py tests/test_source_retrieval.py tests/test_source_keywords.py tests/test_source_publication.py tests/test_database.py tests/test_models.py tests/test_source_acquisition.py tests/test_source_http_socket.py tests/test_markdown_locators.py tests/test_api.py -q --tb=short --junitxml=.local/hybrid-retrieval/tests.xml
uv run --locked ruff check
uv run --locked ruff format --check
git diff --check
```

进程内注入既有受限测试凭据及真实本地模型目录，378 passed，0 skipped；XML 保存随机合成库名、真实模型配置 ID 和明确的合成输入标记。包括迁移/重复升级/ORM 无差异、真实 cr_app/RLS/最小权限、两路 LIMIT 前空间/历史/状态诱饵、维度/零/NaN/模型/版本关联错配、不完整 ready 拒绝、重复构建、推理/向量写入/激活失败回滚、固定历史证据、排序/去重，以及既有采集/定位/双 backend 发布竞争。Ruff/格式通过，未运行无关前端或远程 worker 构建。

对象故障是明确合成 SyntheticS3；真实 boto3 对本地合成 HTTP S3 服务的协议回归仍保留，均不是 MinIO 验收。几何向量替身仅用于已知排名回归，配置带 test_double 标记；另使用已校验的真实本地权重，验证合成中文“小猫在窗边睡觉”被英语 query “A kitten is sleeping by the window.” 在关键词无命中时召回，并经真实 DB/CLI 与对象替身核验原文。这只证明语义召回机制，不宣称真实资料检索质量、Recall/MRR 或 EVALUATION 达标。

本轮对既定 GitHub raw README、commit `a24fc97778fca67cfac4cd3fc63e508ee1d29f59` 仅有限复验，仍 `read_failure`，保存 `.local/hybrid-retrieval/live/failure-d71d0c6c33ba47b4b5f9d91feb9a4114.json`。未获得 live 快照。没有可用于业务 sources 前缀的既有授权 MinIO 配置，未借用 infrastructure-checks、扩大权限、关闭 TLS 或修改服务；真实公网/MinIO 业务链仍未验收。

四阶段：1 限定关键技术验证通过；2 工程骨架有限收口；3 已推进到本地模型/正式向量持久化/精确混合检索与证据回读机制，真实公网/MinIO、完整质量评测和研究图/报告/Web 仍待完成；4 未开始。本轮提交推送后停止，等待验收。
