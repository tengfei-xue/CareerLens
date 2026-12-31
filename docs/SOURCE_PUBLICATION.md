# 阶段 3：受控 Markdown 来源发布

本工作包接入已存在的 PostgreSQL `sources/source_versions/chunks` 与 S3 客户端，只提供受控本地服务/CLI，不实现 Web、OIDC、私有上传、Embedding 或 Agent 图。关键词检索与证据回读已由后续工作包接入，见 [KEYWORD_RETRIEVAL](KEYWORD_RETRIEVAL.md)。真实公开来源仍受网络阻塞；本文的成功入库证据全部使用明确标记的合成输入。

2026-10-22复用用户现有服务器MinIO的真实兼容性核验为 **BLOCKED**：当前业务凭据sources前缀PUT被403拒绝；管理身份合成诊断的第二次同键条件PUT仍200，未执行要求的412拒绝。首次对象回读成功不等于条件创建或业务发布通过。未修改服务/权限/发布契约，详见 [真实存储命令与限制](validation/S3-EXISTING-MINIO-COMPAT-01-server-commands.md)。

后续版本能力核验仍 **BLOCKED**：既有CR桶所在部署backendType=FS，启用版本控制HTTP501/NotImplemented，回查未启用，详见 [独立实际记录](validation/S3-EXISTING-MINIO-VERSION-01.md)。原版本方案不能实施。用户已接受 [摘要绑定方案](validation/S3-EXISTING-MINIO-INTEGRITY-01.md)，实现见 [ADR-0012](adr/0012-source-object-integrity.md)：新发布采用数据库摘要锚及失配拒绝；不再要求服务原子条件创建，也不宣称原门禁通过。真实 MinIO 业务身份门禁仍待独立验证。

## 使用入口与信任边界

先按 [PUBLIC_MARKDOWN](PUBLIC_MARKDOWN.md) 产生快照和 bundle。可信本地操作者通过进程环境注入现有受限配置（不将凭据放在命令行、不修改已有 `.env`）：

- `CR_DATABASE_URL`：真实 `cr_app` LOGIN，不接受管理员、表 owner、BYPASSRLS 或角色继承。
- `CR_IMPORT_ACTOR_ID` / `CR_IMPORT_WORKSPACE_ID`：管理流程已初始化的有效主体和空间 UUID。本 CLI 不创建或修改用户、成员关系，不从 bundle 或模型获取身份；这不是面向任意用户的认证接口。
- `CR_S3_ENDPOINT`、`CR_S3_BUCKET`、`CR_S3_ACCESS_KEY`、`CR_S3_SECRET_KEY`、可选 `CR_S3_REGION`：既有专用私有桶和业务受限凭据。沿用 `Settings`，其余已有必填配置（如 `CR_REDIS_URL`）仍需提供，本入口不连接 Redis。

```sh
uv run --locked python -m cr_core.sources.import_cli .local/markdown/<run_dir>
```

输出保留 `source_id`、`source_version_id`、`object_key`、`chunk_count` 和 `reused`，新增 `storage_format`、`manifest_sha256`。成功退出码 0；失败为 1，stderr 仅输出稳定错误码与必要的候选对象前缀，不输出 DB/S3 原始异常、凭据或正文。服务入口为 `publish_bundle(run, engine, WorkspaceContext(...), SnapshotObjects(client, bucket))`；受控调用方对注入的存储客户端/数据库端点负责。

本地文件可以是合成输入；通过哈希和 locator 校验不代表证明文件来自公网。操作者不得将 fixture SHA 宣称为真实 commit。新采集使用 framing 收窄后的 `github-raw-markdown-v2`；旧 v1 本地产物仍可导入，原采集配置不会被改写。

## 对象约定与权限

复用 `cr_core.storage.storage_client`（既有 boto3、连接/读取超时与签名），构造时设置 standard / total_max_attempts=1。写入前核对实际客户端预算，并为每个 PUT 挂当前客户端/调用线程的 before-send 拦截，第二次发送即拒绝，finally 注销；防止 S3 区域重定向绕过普通重试预算。受控注入的真实 boto3 客户端也须使用该配置；测试替身明确不代表真实服务。不创建桶，不修改策略、服务、系统配置或 `.env`。业务对象使用独立 `sources/<workspace UUID>/<attempt UUID>/` 前缀：

| 对象 | 内容 |
| --- | --- |
| `snapshot.bin` | 不变的原始 UTF-8 字节，保留 CRLF/BOM/中文/emoji |
| `chunks.json` | 完整已验证 bundle，包含纯空白片段及原始 ordinal/locator |
| `manifest.json` | schema/导入版本、workspace、快照元数据（请求/最终地址、获取时间、真实或明确合成的 commit、原文哈希、采集配置）、解析/分块配置、配置指纹、对象键、省略的纯空白 ordinal；新格式另含每个 blob 精确 SHA256、字节长度 |

`source_versions.object_key` 指向 manifest；新发布明确使用 `sha256-v1` 存储格式、`markdown-publication-sha256-v1` manifest schema。每次候选使用新的 UUID，并使用普通 PUT，不发送条件创建头、不执行 HEAD-then-PUT。先从可信本地原文和 canonical bundle JSON 计算每个 blob 的 SHA256/大小，再序列化 manifest 并计算其摘要；三个对象上传并逐字回读后，才把该摘要和格式一起插入短 DB 发布事务并封存。manifest 回读上限 1 MiB，bundle 上限 64 MiB。新键仅隔离尝试，不能阻止存储侧覆盖；已被覆盖或删除的原文不能由摘要恢复。

业务凭据至少需授权目标专用桶 `sources/<指定 workspace>/*` 的 PutObject/GetObject，并由存储管理员保证桶私有；导入器不需要 List/Delete/桶管理权限。**阶段 2 既有 `infrastructure-checks/*` 凭据不能导入业务来源**，不得借用该诊断前缀或扩大其权限。本工作包没有对现有 MinIO 执行业务授权、部署或发布；其真实业务桶/凭据验证仍需在具备既有授权的环境进行。

## 发布事务和幂等

1. 重新读取 `snapshot.bin`、`snapshot.json`、`chunks.json`，执行完整 `load_bundle` 校验；完全忽略 `verification.json`。失败不会写对象或数据库。
2. 短只读 `workspace_session` 校验实际受限角色、有效主体/成员/空间，查询来源及版本。已有 ready 版本的 DB chunks 也逐项核对；缺失授权在访问对象前拒绝。
3. 事务结束、连接归还后执行上述 S3 写入/回读。没有下载、对象或文件操作占用数据库事务。
4. 再次进入相同 tenancy 边界，INSERT source ON CONFLICT DO NOTHING，按 source→version 锁顺序锁定来源并复查去重。新版本先 indexing，批量写 chunks，按 DB 回读的正文、ordinal、哈希及 locator 核对完整行集合，才更新 ready；数据库设置 published_at，然后切换 source.active_version_id/status。整个发布在同一外层事务中提交；无持久化的半发布状态。锁等待上限 3 秒，沿用现有逐语句超时；冲突/超时让事务回滚，不在失败事务中继续执行。
5. 新版本提交后沿用 ADR-0008/0009 封存与激活约束。首批发布的 `retrieval_index=none` 只表示原文/分块完整；后续关键词工作包在 ready 前写分词索引并核对，配置改为 `markdown-keyword-v1`，新建版本，不原地改写旧封存 chunk。ready 仍不代表已建立向量索引。

来源 canonical_uri 为 `repository_uri#<UTF-8 编码 path>`，是跨 commit 的逻辑文件身份，不作为请求地址。版本去重使用现有唯一键 `source_id + content_hash + parser_version + index_config_version`；首批 index_config_version 为 `markdown-publication-v1:<SHA256>`，现在新发布使用 `markdown-keyword-v1:<SHA256>`，指纹覆盖导入/空白/分词策略、分块参数、采集配置、commit 及新发布的 storage_format。前缀仍兼容关键词/混合检索过滤，摘要部分区分新格式；历史指纹算法保持原样。因为现有唯一键不含 commit，这能避免两次不同 commit 的相同字节误用旧 provenance。完整配置保存在 manifest，不只留下不可解释的哈希。

同空间重复导入复用已封存版本，回读对象再确认，不重复写对象/版本/chunks、不改首次 fetched_at、不重新激活历史版本。不同 workspace 独立来源、版本、对象键。新 commit、新正文、新采集/解析/分块配置创建新版本并激活，旧 locator 保持原文。并发重复导入在 source 行锁下串行化，只发布一个版本；输家复用赢家，返回自己未引用候选的 retained_prefix。

已 disabled/deleted 的 source 明确拒绝。命中 pending/indexing/failed/deleted 的既有版本也拒绝，不接管其他构建、不复活 tombstone、不覆盖封存内容。

## 空白与数据库兼容

新增迁移 `0011_source_integrity` 及 ORM 字段 storage_format/manifest_sha256；readiness 和发布 guard 精确要求新 revision。历史行标为 legacy-v1 且摘要 NULL，不重写原内容、不根据当前对象伪造历史摘要。新 sha256-v1 行必须有合法 SHA256，字段同样被现有触发器永久封存；未知格式/缺摘要拒绝，不自动 fallback。维护迁移后启动匹配应用，服务器迁移/部署未在本任务执行。import/search CLI在构造存储client前检查共同schema；worker在模型、采集、对象和checkpoint操作前检查，不匹配交给调用方已有lease恢复。

`SnapshotObjects.stage` 返回内部不可变 ObjectReference；load/verify 必须接收该引用。read_evidence 从授权 DB 快照构造引用，先比 manifest 原字节摘要再解析，再比 blob 摘要/大小，最后执行原有内容、locator、DB 原文哈希/来源/配置比较及二次授权。两次授权包含新字段。legacy-v1 按既有自洽和 DB 后置校验读取，不冒充新增完整字节保护。发布去重和竞争输家传递 DB 赢家的相同引用，损坏时失败，保留自己的候选；旧报告来源版本指向不变。

- 空文件或全文纯空白：`empty_or_whitespace_document`，发布前拒绝，保留本地原字节，不创建对象/DB 行。
- 混合文档的纯空白 chunk：依据 `str.isspace()` 省略其数据库行，manifest 显式记录 ordinal；完整原文/bundle 仍保存这些字节。其余 chunk 不 trim、不重新编号、不移动偏移，数据库 ordinal 可有间隔。DB 验证比对的是该策略下完整的预期行集合，不能因此遗漏有正文的 chunk。
- PostgreSQL text/JSONB 不支持 NUL：`postgres_text_nul_not_supported`，明确拒绝而非替换或吞掉字符。

## 失败与保留

| 情形 | 行为 |
| --- | --- |
| 校验、身份、来源状态不合格 | 在对象写入前失败，无发布 |
| PUT 拒绝、部分写入、PUT 成功但确认丢失、回读不一致 | `object_stage_failed`，不开始发布事务；返回候选前缀，可能有部分对象 |
| chunks/ready/激活或 DB commit 失败 | DB 整体回滚或提交结果未知；保留全部候选对象，返回 `database_publication_failed` 或具体已知错误码，不谎称 DB 一定没有提交 |
| commit 实际成功但确认丢失 | 不删对象；重试重新读取 DB 的已封存版本并去重，避免删除已经被提交的原文 |
| 重复导入发现既有对象损坏/缺失 | 明确失败，不用新对象覆盖已有封存引用 |

PUT 的超时、错误、重定向二次发送或确认丢失均返回 object_stage_failed 并保留候选；不猜测成功、不自动同键重放或删除。

当前没有自动孤儿清理器，也不调用 DeleteObject。失败/竞争可能留下未引用对象；未来清理必须先用 DB 引用和提交状态对账，不能根据一次异常直接删除。崩溃可能来不及输出候选前缀；仍不能假设无对象写入。CLI 不持久化任务/操作台账，不宣称任务恢复或跨 S3/DB 的分布式 exactly-once。

## R1 摘要绑定实际验证（2026-10-22）

新schema/DB回归89 passed，发布/证据/wire回归97 passed，受影响hybrid/workflow/tasks/graph/API/CLI回归136 passed、1 deselected、0 skipped。均为隔离loopback PostgreSQL及明确合成对象；完整命令、额外边界验证、测试失败及修正见 [R1记录](validation/S3-EXISTING-MINIO-INTEGRITY-01.md)。真实现有MinIO业务门禁尚未执行。

## 历史实际验证（2026-10-20）

2026-10-21 并发补验：保留单连接池对象边界测试，新增两个连接池容量为 2 的真实 `cr_app` 竞争场景，分别覆盖新来源唯一键和既有来源 `FOR UPDATE` 行锁。关键 SQL 前双参与者屏障，赢家持锁等待观察者；管理员只观察 `pg_blocking_pids`，确认两个不同 backend 的实际阻塞后放行。核验仅一新建/一复用、唯一 ready 版本、完整 chunks/locator、激活指针及输家三个未引用候选对象保留。未修改产品实现。独立运行发布与数据库回归 104 passed，Ruff check/format 通过；忽略目录 `.local/publication-race/tests.xml` 记录 backend PID 和阻塞 PID。对象仍是明确合成替身，不代表真实 MinIO 或公网验收。

运行时通过既有忽略凭据文件注入 `CR_DB_TEST_ADMIN_URL` / `CR_DB_TEST_APP_PASSWORD` 到进程环境，未改 `.env` 或服务。管理员仅新建随机合成库、迁移和初始化测试主体；产品参与者全部使用真实 `cr_app` LOGIN、FORCE RLS 和现有 `workspace_session`。

```sh
uv run --locked pytest tests/test_source_publication.py tests/test_database.py tests/test_models.py tests/test_source_acquisition.py tests/test_source_http_socket.py tests/test_markdown_locators.py -q --junitxml=.local/source-publication/tests.xml
uv run --locked ruff check packages/core/src/cr_core/sources tests/test_source_acquisition.py tests/test_source_http_socket.py tests/test_markdown_locators.py tests/test_source_publication.py
uv run --locked ruff format --check packages/core/src/cr_core/sources tests/test_source_acquisition.py tests/test_source_http_socket.py tests/test_markdown_locators.py tests/test_source_publication.py
```

- 288 passed，0 failed/skipped：23 项新发布测试、79 项既有真实数据库封存/RLS/竞争、1 项模型、185 项采集/定位/真实 HTTP socket 回归。
- 发布测试库名称记录在 `.local/source-publication/tests.xml` 的 `publication_test_database` 属性；PostgreSQL 16.15 / pgvector 0.8.2，合成库保留、未自动 DROP。证据还记录真实 runtime LOGIN。
- 覆盖成功发布/激活、保存原始字节与 locator JSONB 往返、重复/新 commit/新配置、双 workspace 隔离、拒绝 owner/错成员、篡改、空白/NUL、对象拒绝/回读损坏/确认丢失、ready 后失败回滚、真实 commit 后丢确认再重试、并发仅一版本、封存/禁用/删除/未完成构建拒绝，以及 CLI 成功/失败。
- 对象故障使用明确标记的 SyntheticS3 测试替身；另用**真实 boto3 客户端**连接合成本地 HTTP S3 服务，验证三个对象往返和实际 `If-None-Match: *` 请求头。均不代表生产 MinIO 成功。不修改其权限、配置、桶或服务。
- 既定来源 `langchain-ai/langgraph` README、commit `a24fc97778fca67cfac4cd3fc63e508ee1d29f59` 有限复验：真实 CLI fetch 退出 1、`read_failure`，失败保存在 `.local/markdown/failure-7bcf94d231da434e98ec13c30198fdac.json`。未获得真实原文/哈希/chunks，未宣称真实来源入库完成。
- Ruff check、format --check、`git diff --check` 通过。未新增依赖、未改锁文件、迁移或基础设施配置，未运行无关 Web/worker/远程队列构建。

四阶段最新状态：阶段 1 限定技术验证通过；阶段 2 工程骨架已有限收口；阶段 3 已推进至 [关键词检索/证据回读](KEYWORD_RETRIEVAL.md)（真实 DB + 合成输入验证），真实公网/MinIO 业务链仍未验收，研究图/报告/Web 未实现；阶段 4 未开始。本轮 Commit/Push 后停止，不自动推进下一项。
