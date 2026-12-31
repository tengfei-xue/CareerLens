# 个性化面试准备模型配置

管理员将受保护且不纳入 Git 的策略文件固定挂载到 `/run/secrets/cr-preparation-model-policy.json`，该路径不作为环境变量配置。单账号策略含 account_id、config、quota。多个账号可使用下文的授权列表。不得把供应商密钥写入策略，也不接受浏览器提交账户、提供商或额度。服务将授权账户、模型、endpoint、输出 adapter 以及价格快照绑定，并保留既有历史 DeepSeek 方案。

对话模型 provider 统一登记在 `packages/core/src/cr_core/research/model_providers.py` 的 `CHAT_MODEL_ROUTES`：每条路由声明 provider、模型、endpoint、thinking 方式和读取密钥的环境变量，生成、HTTP 传输、方案校验、策略准入和工作区授权都从这张表派生，前端标签对应 `apps/web/src/lib/model-providers.ts`。当前默认 provider 为七牛云（`qiniu`），模型 `deepseek/deepseek-v4.1-flash-1017`，OpenAI 兼容 API 为 https://api.qnaigc.com/v1/chat/completions，关闭 thinking。用户可保存自己的对话模型 API Key；服务端以 AES-GCM 加密后按工作区、用户和 provider 隔离存储，状态接口只返回是否配置及来源，永不回显密钥。运行任务时优先使用当前用户自己的密钥，没有时才回退到进程环境的 `QINIU_API_KEY`。`CR_CHAT_MODEL_PROVIDER` 选择生效路由，只有 provider 与模型都等于生效路由的策略才会被准入。智谱路由仍可通过该变量启用；旧 DeepSeek 路由只保留历史绑定，不能用于新任务，历史绑定不能发起新的上游请求。

更换 provider：在 `CHAT_MODEL_ROUTES` 增加一条路由并同步前端路由表；新增一个 Alembic migration，把新 provider 加入台账校验函数与 CHECK 约束（参考 `0093_qiniu_provider`）；在环境中设置 `CR_CHAT_MODEL_PROVIDER` 和该路由的密钥变量，为新 provider 插入预算账户并更新策略文件。业务代码不需要改动。v5 通过 JSON 模式返回报告，仍要求通过原有的严格 Schema、完整成果与引用校验。v3/v4 的请求与校验格式保持不变。

## 多账号策略

仍使用同一个固定挂载路径 `/run/secrets/cr-preparation-model-policy.json`。多账号格式的顶层字段为 `schema_version: "preparation-model-registry-v1"` 和 `entries`。每个条目含 `workspace_id`、`actor_id` 和 `policy`，其中 `policy` 与单账号格式相同。每个工作区和账号组合只能配置一条，授权账户 ID 也不能重复。

API 从已认证请求或受控本机身份选择条目。没有匹配策略时保留草案，并提示模型暂不可用。已有待确认方案可以取消，即使模型策略暂时不可用。

## 价格与额度

七牛云 `deepseek/deepseek-v4.1-flash-1017` 的价格尚未在本仓库核对。实际创建授权账户时，必须以七牛云控制台或公开价格页为准记录价格快照和可核对的证据摘要；未核对前只能使用不低于实际价格的保守上限。价格变更后创建新的账户/授权版本，不覆盖历史账本。

每次准备任务最多发起一个请求。模型配置、真实 usage 和单次额度进入现有持久台账。服务先按输入和输出上限预留，再按供应商实际 usage 记录消耗。未知结果进入 UNKNOWN 并禁止自动重试。

## 受保护的部署配置

将策略和密钥放在各自受保护的主机文件或环境变量中，不写入仓库、容器镜像、Web 或日志。在 CR 项目目录的 .env 设置：

- CR_PREPARATION_MODEL_POLICY_HOST_PATH：策略文件绝对主机路径。
- CR_CHAT_MODEL_PROVIDER：生效的对话模型路由，默认 `qiniu`，同时传给 API 和 worker。
- CR_MODEL_CREDENTIAL_KEY：32 字节 URL-safe Base64 主密钥，API 和 worker 必须使用同一个值。它只用于加密和解密用户保存的模型密钥；丢失后已保存的用户密钥无法解锁，需要通过界面重新填写。
- QINIU_API_KEY（或所选路由的密钥变量）：仅作为 Worker 的服务端回退密钥，不写入数据库。

本地生成主密钥可运行：

```powershell
python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

把输出仅写入受保护的本地环境文件或部署密钥，不要提交到 Git。从项目根目录启动时叠加 infra/compose.chat-model.yaml。该 override 将策略只读挂载至 API 容器，向 API 和 worker 传入同一个主密钥，并只在 worker 中保留服务端回退密钥。启动前确认当前 checkout 的 migration 已应用至 Alembic head。迁移和 provider binding 不应通过手工改库完成。

向量模型与对话模型相互独立：向量只使用 Jina（或离线 local），对话模型密钥只用于对话模型，不会影响向量选择。叠加 infra/compose.embedding.yaml 把 CR_EMBEDDING_* 与 JINA_API_KEY 传给 worker。详见 [LOCAL_EMBEDDING](LOCAL_EMBEDDING.md)。

策略需按当前目标 adapter 重新生成 artifacts hash；旧 DeepSeek prompt/schema/payload hash 不能复用。adapter 摘要变化时，策略会拒绝加载并保留待审查草案。

## 用户授权闭环

创建面试准备方案只产生待确认方案。用户需看到模型供应商与版本、传输的数据类型、引用资料范围、单次请求次数、token 上限、费用上限及授权有效期，再确认具体版本。只有确认后才预留费用和投递 worker。浏览器只发送被审阅的 revision、digest 和 decision。

HTTP 结果未知时读取服务端账本状态，不得重放请求。配置缺失、摘要不匹配或授权无效时返回 PREPARATION_MODEL_UNAVAILABLE（503）并保留草案，不切换到另一模型或本地提纲。

v5 已用真实供应商和项目传输生成三类准备成果，详情见 [验收记录](validation/F1-MODEL-PERSONALIZED-OUTPUTS.md)。真实报告在发布环境中的入库和回读需单独验收。
