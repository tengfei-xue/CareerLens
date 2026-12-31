# 阶段 3：空间内关键词检索与证据回读

本工作包提供正式来源表上的受控本地服务/CLI。真实 PostgreSQL / `cr_app` 与明确合成输入已验证；没有接入 Agent 图、LLM、Web、OIDC、Embedding 或向量融合。小集合只验证机制，未完成真实资料检索质量评测。

后续 Embedding/向量融合已由 [HYBRID_RETRIEVAL](HYBRID_RETRIEVAL.md) 工作包落地。当前关键词入口同时支持 keyword 与 hybrid 新配置；历史 unindexed 仍不参与召回，旧引用读取保持兼容。下文 330 是此前独立验收基线，最新回归/迁移见后续记录。

## 分词与版本

依 ADR-0003，在正式 core 新增唯一运行依赖 `jieba==0.42.1`，由既有 uv.lock 固定包哈希；不导入 spikes，也不升级其他依赖。入库和查询均调用 `cr_core.sources.keywords.tokenize`：

- 常用汉字范围 U+3400–U+9FFF 使用包内固定字典、`HMM=False`；不加载用户词典、共享临时缓存或在线资源。字典 SHA256 为 `7197c3211ddd98962b036cdf40324d1ea2bfaa12bd028e68faa70111a88e12a8`，启动使用时校验。
- ASCII 英文/技术标识符保留完整小写形式，附加 camelCase、snake_case、点分组件和数字子词。例如 `graph.add_node` 同时保留 `graph.add_node / graph / add / node`；`HTTPServer` 保留 `httpserver / http / server`。数字单独保留。
- 词项排序去重，空白、emoji、标点和范围外字符不产生词项；不做语义扩展、停用词删除、英文词干化。原始正文、CRLF、Unicode、哈希和 locator 均保持不变。外部指令仅被分词为数据。

分词文本在对象暂存/数据库发布前生成，写入独立 `chunks.tokenized_text`；现有 generated `to_tsvector('simple', tokenized_text)` 与 GIN 索引继续使用。完整 DB 行集合核对包括分词字段，完成后才封存 ready 并激活。

新的配置 ID 为 `markdown-keyword-v1:<配置 SHA256>`，manifest 保存分词器/字典、simple、OR 查询与排名策略，指纹仍覆盖采集/分块/commit/空白策略。重复同配置复用；同原文的旧 `markdown-publication-v1:*` / `retrieval_index=none` 不会被改写或视为已索引。用原本地 bundle 再导入会创建新版本并激活，旧封存行/对象/引用保持。无需 Migration：现有字段、generated tsvector、GIN 和封存约束足够。

## 查询与授权

服务入口：`search_keywords(engine, WorkspaceContext(...), query, top_k=10)`。使用现有 `workspace_session` 与真实受限 `cr_app`，不接受 owner 或 BYPASSRLS。SQL 使用绑定参数，OR tsquery 只由受限分词字符构造，用户输入不拼进 SQL。

三表 workspace、source=active、source.active_version_id、version=ready、published_at 非空、新关键词配置前缀等谓词均在同一 SELECT 的 WHERE 中，先过滤再 ORDER/LIMIT。返回 source/version/chunk UUID、原文、完整 locator 和 `keyword_score`。历史旧版本、其他空间和 disabled/deleted/pending 来源不参与当前检索。

得分是 PostgreSQL `ts_rank_cd(..., normalization=0)` 的关键词得分，越大越靠前；不是置信度、百分比或引用支持性判断。词项已经去重，不按原文重复词频作质量保证。相同得分依 source UUID、version UUID、chunk ordinal、chunk UUID 排序，重复查询顺序稳定。

查询长度为 1–512 个 Python code point，最多 64 个去重词项、单词项最多 256 UTF-8 字节；`top_k` 必须为整数 1–20。无词项的合法查询在授权后返回空列表。返回最多 20 条、每条正文不超过 16000 字符。服务和 CLI 共用 `serialize_response`：`ensure_ascii=True`、紧凑 JSON、禁止 NaN，整体响应（包括 success/hits 或 evidence 包装字段、重复引文和末尾换行）上限 2 MiB。先完整序列化检查再输出，超限 `response_too_large`，没有部分 stdout，不截断正文或 locator。空查询、NUL、过长查询与非法 top_k 返回稳定错误码。

## 固定版本证据

`read_evidence(engine, identity, SnapshotObjects(...), EvidenceReference(...))` 先在短数据库事务中授权并核对传入 source/version/chunk ID、正文、locator 与 chunk 哈希。没有授权、来源已禁用/删除、版本 tombstone 或引用错配时，不读取对象。

事务结束、连接归还后读取该版本的 manifest/raw/bundle。对象键严格绑定当前 workspace 和候选 UUID，子对象地址由本地推导，不能跟随 manifest 指向其他键。manifest 限 1 MiB、raw 受保存采集配置上限（至多 8 MiB）限制、bundle 限 64 MiB。所有响应体均关闭。

重新验证完整 bundle 和原始 UTF-8、配置指纹、路径/commit、原文 SHA256、DB 版本元数据、ordinal 及引用正文；再按 ADR-0003 校验字符/字节/行范围并恢复原文。存储读取结束后，再以新短事务检查授权和版本绑定，读取期间撤销访问时拒绝返回。不会在 DB 事务内执行对象网络操作。

历史引用用固定 version/chunk ID，不要求它仍为 active_version；新版本激活后仍回读旧原文。source 必须仍 active、被引版本必须仍 ready/已发布。旧 unindexed manifest 仅支持授权证据恢复，不能因此参与关键词召回。对象缺失、损坏、配置/locator 篡改和自洽的其他快照替换都明确失败，无覆盖、修复或 active_version 回退。

## 受控 CLI

沿用 [SOURCE_PUBLICATION](SOURCE_PUBLICATION.md) 的进程级受控配置：`CR_DATABASE_URL` 为受限 cr_app；`CR_IMPORT_ACTOR_ID` / `CR_IMPORT_WORKSPACE_ID` 是管理流程已经建立的主体/空间。名字沿用导入入口，但同样用于本地检索操作者，不从正文、引用文件或模型取得身份。配置其他现有 Settings 必填项；本入口不连接 Redis。

```sh
uv run --locked python -m cr_core.sources.import_cli .local/markdown/<run_dir>
uv run --locked python -m cr_core.sources.search_cli query "中文 StateGraph graph.add_node" --top-k 5
# 将输出 hits 中的一条完整对象保存到忽略目录的 reference.json：
uv run --locked python -m cr_core.sources.search_cli evidence .local/source-retrieval/reference.json
```

query 返回 JSON hits，不读取 S3。evidence 文件可为一条命中（允许附带 keyword_score）或严格 EvidenceReference JSON，最多 2 MiB，成功输出 verified 与 restored_text。证据文件只是待验证数据，不能赋予访问权限。CLI 不自动写文件或覆盖已有文件；人工保存含正文的输出应使用忽略目录。失败退出 1，仅输出稳定错误码，不记录 DB/S3 原始异常、凭据或敏感请求头。

证据入口需要已授权的业务桶 GetObject；导入另需 PutObject。继续使用 `sources/<workspace>/*` 和既有 TLS/超时/条件写入配置，不借用 `infrastructure-checks/*`，不创建权限或修改服务。`SnapshotObjects.load` 是内部对象适配器，不提供独立用户授权；业务必须通过 `read_evidence`。

## 本轮验证（2026-10-21）

后续响应边界修复：`tests/test_source_response.py` 与真实数据库检索/分词回归共 47 passed；命令 `uv run --locked pytest tests/test_source_response.py tests/test_source_retrieval.py tests/test_source_keywords.py -q`，证据 `.local/response-limit/tests.xml`。覆盖中文/emoji 的 20 条合法长度命中、完整包装/换行、恰好上限/超一字节、证据重复引文，以及 CLI 超限无部分输出。全仓 Ruff check/format 通过。下方 330 是此前独立验收基线，不冒充本次全部运行。

通过既有忽略凭据文件向测试进程注入管理员建库连接和 `cr_app` 密码，未修改 `.env`、宿主服务或安全配置。管理员只创建随机合成测试库/主体、迁移并观察锁，业务操作使用真实 cr_app LOGIN。

```sh
uv run --locked pytest tests/test_source_retrieval.py tests/test_source_keywords.py tests/test_source_publication.py tests/test_database.py tests/test_models.py tests/test_source_acquisition.py tests/test_source_http_socket.py tests/test_markdown_locators.py -q --junitxml=.local/source-retrieval/tests.xml
uv run --locked ruff check
uv run --locked ruff format --check
git diff --check
```

- 330 passed，0 failed/skipped；证据在忽略的 `.local/source-retrieval/tests.xml`，含真实数据库名。覆盖中英文/标识符、无命中、稳定排序、LIMIT 前空间/旧版本/不可访问来源过滤、新配置重建、历史原文、错身份、对象缺失/损坏/结构化篡改、数据库元数据绑定、授权撤销、失败发布保持旧检索，以及既有定位/采集/封存/双 backend 竞争回归。
- 合成对象测试使用明确标注的 SyntheticS3 故障替身，每次对象操作检查单连接池没有被占用。另一个测试使用真实 boto3 对合成本地 HTTP S3 协议服务，核验条件写入、对象往返和新 load 回读；它不是 MinIO 服务验收。
- 既定真实来源为 `https://raw.githubusercontent.com/langchain-ai/langgraph/a24fc97778fca67cfac4cd3fc63e508ee1d29f59/README.md`。本轮有限复验 CLI 退出 1、`read_failure`；原始错误保存在 `.local/source-retrieval/live/failure-2957aed9675245a983cac8d0547b3aa7.json`。未获得 live 快照/原文哈希，不能宣布真实公网来源链路完成。
- 当前没有已提供且可用于 `sources/<workspace>/*` 的既有授权业务存储配置；旧诊断凭据不适用，没有尝试扩大或借用其权限。既有 MinIO 业务发布/检索回读仍未验收。
- Ruff check、format --check 通过；锁文件仅新增 jieba，无其他升级/迁移。未运行无关前端、worker 或远程队列构建。

四阶段：1 限定技术验证通过；2 工程骨架有限收口；3 已实现受控采集/定位/正式存储适配与关键词检索/证据回读机制，真实公网和 MinIO 业务链未验收，研究图/引用报告/Web 尚未实现；4 未开始。仍需完整 EVALUATION 检索集检验质量。本工作包提交推送后停止，等待验收。
