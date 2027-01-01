# 个性化面试准备模型配置

API 通过 `preparation_model_policy_file` 读取受保护的策略文件，默认路径为 `/run/secrets/cr-preparation-model-policy.json`。单账号策略含 `account_id`、`config`、`quota`。策略中只保存授权、模型、适配器及价格快照，密钥单独管理。

`packages/core/src/cr_core/research/model_providers.py` 的 `CHAT_MODEL_ROUTES` 登记服务商、模型、端点、thinking 和输出上限，前端标签对应 `apps/web/src/lib/model-providers.ts`。平台默认 `chat_provider=qiniu`，未指定 `chat_model` 时沿用 `deepseek/deepseek-v4.1-flash-1017`。`0120` 起也可指定 `deepseek/deepseek-v4.1-flash-1214`。两者均使用七牛 OpenAI 兼容端点，关闭 thinking。策略须与所选服务商和模型一致。已确认的任务绑定到原版本，变更版本后需重新确认。

新增模型需同时更新前后端路由表、台账约束和 Alembic 校验函数，并为对应版本配置预算账户与策略。v5 通过 JSON 模式返回报告，仍要求通过严格 Schema、完整成果与引用校验。

## 多账号策略

多账号格式的顶层字段为 `schema_version: "preparation-model-registry-v1"` 和 `entries`。每个条目含 `workspace_id`、`actor_id` 和 `policy`，其中 `policy` 与单账号格式相同。每个工作区和账号组合只能配置一条，授权账户 ID 也不能重复。

API 按工作区和账号选择条目。首项还用于给新账号分配预算账户，用户自带模型也需要授权模板。无法取得有效授权时保留草案，并可选择仅用已有资料生成基础方案。已有待确认方案可以取消，即使模型策略暂时不可用。

## 价格与额度

七牛云 1017 和 1214 两个版本的价格尚未在本仓库核对。实际创建授权账户时，必须以七牛云控制台或公开价格页为准记录价格快照和可核对的证据摘要；未核对前只能使用不低于实际价格的保守上限。价格变更后创建新的账户/授权版本，不覆盖历史账本。

每次准备任务最多发起一个请求。模型配置、真实 usage 和单次额度进入现有持久台账。服务先按输入和输出上限预留，再按供应商实际 usage 记录消耗。未知结果进入 UNKNOWN 并禁止自动重试。

## 受保护的部署配置

从仓库根目录启动时，API 和 Worker 读取同一个 `.env`。同名进程变量优先。设置页展示平台对话模型、密钥是否配置、检索模型和策略状态。查看设置只读取配置，确认方案时再检查账户和额度。

- `chat_provider`、`chat_model` 和 `chat_base_url` 指定对话服务，七牛地址可填 `https://api.qnaigc.com/v1`。
- `chat_api_key` 用于所选平台服务，用户选用其他服务商时使用其单独保存的密钥。
- `model_credential_key` 为 32 字节 URL-safe Base64 主密钥。留空时在 `.local/model-credential.key` 原子创建。API 与 Worker 必须共享并备份该文件，或显式使用相同主密钥。
- `preparation_model_policy_file` 指向 API 可读取的策略文件。容器中需提供对应挂载，主机文件路径须映射为容器内路径。

向量检索独立使用 `embedding_provider`、`embedding_model`、`embedding_base_url` 与 `embedding_api_key`。详见[检索模型配置](DEPLOYMENT.md#普通研究的检索模型)。

策略需按当前目标 adapter 重新生成 artifacts hash；旧 DeepSeek prompt/schema/payload hash 不能复用。adapter 摘要变化时，策略会拒绝加载并保留待审查草案。

## 用户授权闭环

创建面试准备方案只产生待确认方案。用户需看到模型供应商与版本、传输的数据类型、引用资料范围、单次请求次数、token 上限、费用上限及授权有效期，再确认具体版本。只有确认后才预留费用和投递 worker。浏览器只发送被审阅的 revision、digest 和 decision。

HTTP 结果未知时读取服务端账本状态，不得重放请求。配置缺失、摘要不匹配或授权无效时返回 PREPARATION_MODEL_UNAVAILABLE（503）并保留草案，不切换到另一模型或本地提纲。

v5 已用真实供应商和项目传输生成三类准备成果，详情见 [验收记录](validation/F1-MODEL-PERSONALIZED-OUTPUTS.md)。真实报告在发布环境中的入库和回读需单独验收。
