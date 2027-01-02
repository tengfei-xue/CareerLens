# 个性化面试准备模型配置

API 通过 `preparation_model_policy_file` 读取受保护的策略文件，默认路径为 `/run/secrets/cr-preparation-model-policy.json`。单账号策略含 `account_id`、`config`、`quota`。策略中只保存授权、模型、适配器及价格快照，密钥单独管理。

`packages/core/src/cr_core/research/model_providers.py` 的 `CHAT_MODEL_ROUTES` 登记服务商、模型、端点、thinking 和输出上限，前端标签对应 `apps/web/src/lib/model-providers.ts`。平台默认 `chat_provider=qiniu`，未指定 `chat_model` 时沿用 `deepseek/deepseek-v4.1-flash-1017`。`0120` 起也可指定 `deepseek/deepseek-v4.1-flash-1214`。两者均使用七牛 OpenAI 兼容端点，关闭 thinking。策略须与所选服务商和模型一致。已确认的任务绑定到原版本，变更版本后需重新确认。

新增模型需同时更新前后端路由表、台账约束和 Alembic 校验函数，并为对应版本配置预算账户与策略。v5 通过 JSON 模式返回报告，仍要求通过严格 Schema、完整成果与引用校验。

## 七牛 1214 按账号授权

在仓库根目录配置 `chat_provider=qiniu`、`chat_model=deepseek/deepseek-v4.1-flash-1214`、`chat_base_url=https://api.qnaigc.com/v1` 和平台密钥。本机使用 `preparation_model_policy_file=.local/preparation-model-policy.json`。管理员执行写入和核对时使用目标库的 `migration_database_url`，API 和 Worker 仍使用受限应用连接。该命令检查迁移基线、台账和成员状态。

```powershell
uv run python scripts/preparation_budget.py preview
uv run python scripts/preparation_budget.py apply --username demo
uv run python scripts/preparation_budget.py check --username demo
```

将 `demo` 换成已注册的登录名。也可用 `--workspace-id` 和 `--actor-id` 同时指定成员。预览只读配置。默认每个账号 30 天共 100 次，每份方案单独确认，最多发起 1 次请求，输入上限 65,536 token，输出上限 16,384 token。可在预览和写入时指定同一组 `--requests 20 --days 7` 等参数。设置页展示可用次数、预留金额和有效期。

同一授权版本重复执行会复用原账户、到期时间和已消耗计数。若数据库已提交但策略文件写入失败，修复文件权限后以原参数重跑。到期或额度用完后由管理员显式指定更大的版本号，例如 `--grant 2`。已停用或因超额、结果不确定被冻结的授权保持停用。策略只适用于已核价的官方端点与 1214 版本，其他模型须另行核价。

2027-01-01 读取的[七牛 1214 公开报价](https://www.qiniu.com/ai/model/deepseek/deepseek-v4.1-flash-1214)中，峰时非缓存输入每百万 token 2 元、输出 8 元。采用两个峰值计算，单次预留上限 0.262144 元，默认 100 次共 26.2144 元。策略关联价格页响应 SHA-256 `16d91c7b199e4781e9b7f29b4d334b79aff7b04722b1206a710e221b73352b22`。授权前应复核当前报价，价格变动需更新价格版本和证据。自带模型的折算额度用于平台台账计量，实际扣费以对应供应商账单为准。

## 多账号策略

工具生成 `schema_version: "preparation-model-registry-v1"` 的注册表，`provision_unlisted: false` 限定逐账号授权。`entries` 中每个条目含 `workspace_id`、`actor_id` 和 `policy`。账号与工作区组合、授权账户 ID 均须唯一。旧注册表省略 `provision_unlisted` 时保留首项模板的自动分配规则。工具要求独立的逐账号注册表。

无法取得有效授权时保留草案，并可选择仅用已有资料生成基础方案。已有待确认方案可以取消，即使模型策略暂时不可用。自带模型的服务商、模型和域名在审阅时按已绑定的配置摘要核对。目标发生变化需重建方案。

确认后任务进入队列，Worker 开始发送前才在事务中预留费用和请求次数。供应商上报用量后，台账记为 `REPORTED`，预留仍待最终账单核对。结果未知进入 `UNKNOWN` 并禁止自动重发。

### 用量与清理

在设置页的“模型用量与核对凭据”查看当前工作区本人任务的预留金额、供应商用量估算和最终结算金额。单条 JSON 凭据含任务、运行和操作编号、调用时间、模型、token 数和金额，金额单位为微元。核对时将凭据交给管理员。自带模型的估算依据平台折算价。

历史清空和注销前会检查待核对用量。管理员按 [ADR-0014](adr/0014-durable-model-operation-ledger.md) 核对可信终账和原发送进程终止证明。当前尚未接入供应商终账证明源，凭据仅供查询。成功生成报告后仍可能保留预留金额和清理阻断。注销还会在数据库事务中逐一检查所有活跃工作区。

## 受保护的部署配置

从仓库根目录启动时，API 和 Worker 读取同一个 `.env`。同名进程变量优先。设置页展示平台对话模型、密钥是否配置、检索模型和策略状态。设置页只读展示策略与本人已绑定的平台预算。确认和执行阶段由数据库复核授权及额度。

- `chat_provider`、`chat_model` 和 `chat_base_url` 指定对话服务，七牛地址可填 `https://api.qnaigc.com/v1`。
- `chat_api_key` 用于所选平台服务，用户选用其他服务商时使用其单独保存的密钥。
- `model_credential_key` 为 32 字节 URL-safe Base64 主密钥。留空时在 `.local/model-credential.key` 原子创建。API 与 Worker 必须共享并备份该文件，或显式使用相同主密钥。
- `preparation_model_policy_file` 指向 API 可读取的策略文件。容器中需提供对应挂载，主机文件路径须映射为容器内路径。

向量检索独立使用 `embedding_provider`、`embedding_model`、`embedding_base_url` 与 `embedding_api_key`。详见[检索模型配置](DEPLOYMENT.md#普通研究的检索模型)。

策略需按当前目标 adapter 重新生成 artifacts hash；旧 DeepSeek prompt/schema/payload hash 不能复用。adapter 摘要变化时，策略会拒绝加载并保留待审查草案。

## 用户授权闭环

创建面试准备方案只产生待确认方案。用户需看到模型供应商与版本、传输的数据类型、引用资料范围、单次请求次数、token 上限、费用上限及授权有效期，再确认具体版本。确认后投递 Worker，发送时预留费用。浏览器只发送被审阅的 revision、digest 和 decision。

HTTP 结果未知时读取服务端账本状态，不得重放请求。配置缺失、摘要不匹配或授权无效时返回 PREPARATION_MODEL_UNAVAILABLE（503）并保留草案，不切换到另一模型或本地提纲。

## 真实服务验收

在独立测试数据库和隔离的 Redis 队列中运行 `uv run pytest tests/test_live_preparation.py -s`。显式设置 `RUN_LIVE_PREPARATION=1`、`BROKER_E2E_REDIS_URL`、`BROKER_E2E_RUN_DIR`，按测试数据库配置说明提供临时 PostgreSQL 连接。将上述对话、向量与 MinIO 参数以大写 `LIVE_` 前缀注入进程，例如 `LIVE_CHAT_MODEL`、`LIVE_EMBEDDING_PROXY` 和 `LIVE_MINIO_BUCKET`。选用关闭版本控制、可读写删除的测试桶。测试使用随机工作区前缀，结束时核对并清理本轮对象。

用例以合成简历和岗位走真实向量化、资料发布、检索、两轮问答、授权确认、Outbox、Redis 与 Celery Worker、付费模型、引用回读及日程导入。仅身份会话使用测试夹具。另可用 `RUN_CHAT_MODEL_LIVE=1` 及显式对话进程变量运行 `tests/test_preparation_model_outputs.py` 中的 `provider-live` 用例，验证发布中断后复用持久结果。
