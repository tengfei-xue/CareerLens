# 部署与运行

本文描述当前代码支持的部署拓扑。历史阶段文档中的 OIDC、固定
`research_workspace_id`/`research_actor_id` 和凭据式 CORS 说明均已失效。

## 外部依赖

Compose 只构建并启动 API、Dispatcher、两个 Worker 和 Web。部署环境必须提供：

- PostgreSQL 16（启用 pgvector），以及受限应用连接 `database_url` 和管理连接
  `migration_database_url`。`migration_database_url` 只交给一次性迁移服务。
- 一个未被其他环境复用的 Redis 数据库或实例。它保存会话、验证码、登录失败计数和
  Celery 队列，不保存账号恢复码密钥。
- 已提前创建且保持私有的 S3 兼容桶。Compose 的 `storage-init` 只校验连接和桶，
  不创建桶，也不启动 MinIO。
- 所有 API 与 Worker 都能访问的模型服务凭据或用户 BYOK 配置。

`.env.example` 是唯一配置模板。真实地址、密码和密钥只写入未跟踪的 `.env` 或部署
系统密钥存储。

## 本地账号与浏览器边界

账号注册、登录、退出和恢复码全部由本项目实现。生产访问必须满足以下条件：

1. Web 与 API 经同一 HTTPS 源提供，例如反向代理把 `/` 交给 Web、把 `/v1` 与
   `/health` 交给 API。
2. 保持 `Origin`、`Host` 与外部 HTTPS 地址一致。API 接受同源写请求和回环开发来源；
   当前没有允许任意生产 Web 域名的 CORS 配置。
3. 使用 HTTPS。HTTPS 会话 Cookie 为 `__Host-cr-session`，设置为 Secure、HttpOnly、
   SameSite=Lax、Path=/，不设置 Domain。不要把它改成跨站 Cookie。
4. 反向代理正确传递原始 `Host` 与 `X-Forwarded-Proto`。不要向公网直接发布
   Compose 的 `127.0.0.1` 端口。

回环 HTTP 仅用于本地开发，此时 Cookie 名为 `cr-session` 且不要求 Secure。不能把
回环地址暴露到公网。

## 恢复密钥与 BYOK 密钥

`recovery_key_file` 是账号恢复码的持久 HMAC 密钥环，默认位于
`.local/local-auth-recovery.keys.json`。它与 Redis 运行数据完全分离；Redis 重启、
清空或暂时不可用都不会改变已有恢复码的计算密钥。

- API 的所有副本必须挂载同一个持久卷和同一份密钥环。不要把该文件放进容器可写层、
  Redis 或每次部署都会重建的目录。
- POSIX 文件权限必须为 `0600`、目录不得对组或其他用户可写；代码会在权限过宽时
  拒绝启动。Kubernetes Secret 应只读挂载并限制到 API 服务账号。
- 备份 PostgreSQL 时必须同时备份该文件；只恢复数据库或只恢复文件都不能恢复旧
  恢复码。
- 密钥环支持多个 `key_id`。轮换时先备份现有文件，再以新的 32 字节随机密钥增加条目
  并原子替换文件，最后把 `active_key_id` 指向新条目。旧条目必须一直保留到所有仍
  引用它的账号完成恢复码更新。就绪检查读取 `local_auth_credentials` 中当前仍被
  账号引用的 `key_id`；历史 `local_auth_recovery_key_usage` 仅保留作审计，不再
  阻止旧密钥退出。不要在轮换时重置所有用户恢复码。
- `legacy-redis-v1` 仅用于从旧部署兼容导入历史密钥；新账号仅使用
  `recovery-v1`。升级前仍须保留旧 Redis 中的 `cr:local-auth:secret`，
  直到密钥环已经生成并完成备份。

BYOK 主密钥文件使用相同共享卷要求，但它与恢复密钥用途不同，不能互相替代。

## 数据库升级

应用严格校验 Alembic head 与 `cr_core.database.BASELINE_REVISION`。当前基线由源码
定义，不再在文档中复制版本号，以免文档和代码漂移。升级流程：

1. 备份数据库和恢复密钥环。
2. 运行 `python scripts/bootstrap_database.py`。它使用管理连接执行 Alembic，
   创建应用角色并核对应用连接权限；应用服务继续使用受限账号。
3. 只有迁移成功后才启动 API 和 Worker。
4. 迁移成功后先启动 API，检查 `/health/ready` 返回 200。该检查会导入仍被历史账号
   引用的旧 Redis 恢复密钥、核对密钥环覆盖全部账号密钥标识并完成持久化。若返回
   `DATABASE_NOT_READY` 或 `RECOVERY_KEY_NOT_READY`，不得开始接收业务流量，也不得
   清理或重建旧 Redis。
5. 备份新生成的密钥环后，才可移除旧 Redis 中的 `cr:local-auth:secret`。版本不一致
   或恢复密钥尚未持久化时 API 必须保持 503，不能绕过检查。

从旧版本升级与空库初始化都必须走同一迁移链。已验证路径包括 `0111 → 0121`
以及全量空库迁移；后续新增迁移必须同时补充两条路径的测试。

迁移 `0120` 扩展七牛模型版本，`0121` 恢复个人数据清除事务对任务投递记录的删除权限。只有授权事务中的专用清除角色可使用该路径。应用就绪检查要求数据库版本与代码基线完全一致。

## 普通研究的检索模型

API 与 Worker 从启动目录的 `.env` 读取小写配置，进程环境同名变量优先，显式空值会清除文件中的对应设置。请从仓库根目录启动，或向每个进程注入相同的配置。更新后重启 API 和 Worker。设置页展示 API 读取到的配置状态，实际请求由 Worker 发出。

- OpenAI 兼容接口使用 `embedding_provider=openai`，配置 `embedding_api_key`、`embedding_model` 和 HTTPS 的 `embedding_base_url`。以 Jina 为例，`https://api.jina.ai/v1` 和 `https://api.jina.ai/v1/embeddings` 指向同一请求地址。选用 `embedding_provider=jina` 会额外发送查询和文档任务参数，两种适配器使用独立索引。
- `embedding_proxy` 留空时直连，填写 `system` 使用 HTTPX 识别的系统或进程代理，也可指定 HTTP(S) 代理地址。代理仅影响检索请求，不参与索引标识。容器中的系统代理取决于容器内环境。
- 远程向量首次入库按有效响应记录维度。新进程按工作区和完整模型配置复用已登记维度。若同一配置存在多种维度，请明确填写 `embedding_dimension`。
- 本地模型使用 `embedding_provider=local` 和 Worker 可读取的 `research_model_dir`。基础面试方案可以直接使用已发布资料。

## 准备方案的模型策略

七牛平台支持 `deepseek/deepseek-v4.1-flash-1017` 和 `deepseek/deepseek-v4.1-flash-1214`。切换版本时同步更新 `chat_model`、策略和预算账户。执行中的授权绑定到已确认的模型版本。

API 从服务端配置 `preparation_model_policy_file` 读取已审核的策略，默认路径为
`/run/secrets/cr-preparation-model-policy.json`。模型名称和提供商须与授权一致，
预算账户须存在于目标数据库，适配器摘要须匹配当前代码。按账号授权工具生成的注册表仅覆盖列出的账号。历史注册表省略 provision_unlisted 时首项依然作为新账号的授权模板。参见[预算配置](preparation-model-configuration.md)。
策略不可用时，用户可选择仅用已有资料生成基础方案。此流程要求有可用的已发布资料，
生成后仍需确认，不调用模型或下载新资料。

用户自带密钥的方案在每次进入待确认状态时，将服务商、接口地址、模型和配置版本的摘要与方案摘要绑定。
`byok_route_bound` 事件只保存这两个摘要。确认时和 Worker 准备发送请求时都会比对绑定。
配置已变更或旧方案缺少绑定时，用户需重新生成或修订方案并确认。已进入执行阶段的任务遇到绑定不一致时会在发送前停止。

## 后台服务

Dispatcher 使用数据库持久游标轮转有工作的用户，超过单页 200 人时不会永久跳过后续
用户。研究投递、岗位发现、学习刷新、控制收敛和过期租约恢复有独立周期；单项失败
不会阻止其他工作类型继续运行。关闭发布型恢复开关不会关闭暂停/取消和租约收敛。

模型任务在 Worker 退出后出现 `model_publish_interrupted`，表示结果已保存在数据库。请从原任务恢复发布，避免另建任务重复计费。若显示 `reconciling`，请核对供应商调用记录再处理。

从 0117 起，调度、任务重试和运维统计使用 `cr_current_research_outbox` 识别当前恢复轮次的最新消息。
被后续恢复或投递替代的消息保留原始发布记录，不计入待发送积压。

API 和所有 Worker 必须连接同一个 PostgreSQL 与 Redis。`cr-job-discovery` 队列由
专用 Worker 消费；普通 Worker 负责研究队列。

Worker 通过带有效期的 Redis 键发送心跳，任务结果按键读取。启动参数包含
`--without-gossip --without-mingle --without-heartbeat`，适用于仅开放键操作的 Redis。
按实例检查时使用 `python -m cr_worker.presence <Worker 完整名称>`，退出码 0 表示心跳有效。

## 运维观测

工作区管理员通过 `/v1/admin/operations` 查看当前工作区、最近 24 小时的脱敏聚合：

- 最老未发布 Outbox 的等待秒数；
- 各类队列待处理数量和最老等待时间；
- 过期 running 租约、暂停/取消请求数量及最老等待时间；
- `reconciling` 数量和最早运行开始以来的时长；
- 模型调用成功、失败、未知、进行中数量，以及完成调用平均/最大耗时；
- 完成运行数量、已生成报告数量和报告生成率；
- 当前/期望迁移版本及是否一致。

快照只返回计数和时间，不返回任务正文、用户标识、模型密钥或数据库错误文本。

## 本地生产构建检查

```sh
uv sync --locked
npm --prefix apps/web ci
npm --prefix apps/web test
npm --prefix apps/web run typecheck
uv run pytest -m "not integration"
python scripts/dev.py up
python scripts/dev.py health
```

隔离集成测试可在专用临时 PostgreSQL 集群上设置 `CR_DB_TEST_TEMPLATE=1`。设置 `CR_DB_TEST_ADMIN_URL`、`CR_DB_TEST_APP_PASSWORD` 和 `CR_DB_TEST_EXPECTED_DATA_DIR` 后，测试会核对回环地址、54341 端口与数据目录。各模块从迁移后的空模板创建独立数据库，结束时清理。数据库迁移套件始终从空库执行。

Docker、真实 PostgreSQL/Redis、真实外部对象存储和真实模型调用取决于部署环境是否
提供对应依赖。未实际运行的检查不得记为通过。
