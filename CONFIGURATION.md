# 配置文件审查指南

本文按仓库当前代码说明配置入口。可接受注释的格式在需要解释的配置旁保留简短中文说明。JSON、npm lock 和 Python lock 格式不接受注释，相关字段含义在本文对应小节说明。

## 本地配置入口

- .env.example 是可公开模板，所有值均留空，在非自解释变量旁说明用途或填写条件。
- 根目录 .env 是本机实际配置文件，包含凭据时不要提交。脚本会在 Docker Compose 中显式加载它。仓库不提供自动生成 .env 的命令，请从模板复制后逐项填写。
- packages/core/src/cr_core/config.py 定义 API 和 Worker 共用的环境变量、默认值和校验范围。
- infra/compose*.yaml 决定每个变量是否传入容器。仅仅写入 .env 不代表变量会自动进入容器。
- 浏览器公开配置通过 Compose 的 next_public_* 构建参数传入，无需另建 apps/web/.env；如使用 Next.js 本地开发，也可在 apps/web 目录单独放置 .env.local。
- infra/compose.offline.yaml 仅约束应用镜像禁止联网拉取，PostgreSQL、Redis 与对象存储不在离线覆盖范围内，由外部环境提供。

## 需要你审查或补充

| 配置事项 | 当前代码要求 | 需要你决定或提供 |
| --- | --- | --- |
| 对象存储 | Compose 启动的 API、Worker 与 storage-init 都需要对象存储，当前使用 MinIO（兼容 S3 协议），配置项统一为 minio_ 前缀：端点、access key、secret key、存储桶与区域。 | 提供可访问的对象存储端点与专用桶，并填入受限的 access key/secret key，实际值写在 .env，不要提交。 |
| Dispatcher 身份 | dispatcher_identity 在启动时要求 workspace UUID 和 actor UUID；投递目标始终从数据库动态发现，不再提供开关。 | 告知要用于后台任务的有效 workspace/actor UUID。 |
| 登录方式 | 系统使用后端自身实现的本地账号登录（注册、登录、找回密码、会话）。启用需 `local_auth_enabled=true`、至少 32 字节的 `local_auth_secret` 与准确的 `web_origin`。 | 生成一个稳定的 `local_auth_secret`，并填写浏览器可访问的 `web_origin`。生产环境不要开启仅供本机回环的 `local_auth_allow_insecure_loopback`。 |
| Chat 模型 | 平台侧由 chat_provider 选择模型路由表中已审核的一条（deepseek、zhipu、qiniu），服务端密钥统一读 chat_api_key；每用户自带密钥使用 model_credential_key 加密。 | 选择 provider，决定是否提供 chat_api_key 作为服务端密钥，并生成一个稳定的 32-byte URL-safe base64 加密密钥。 |
| Embedding | embedding_provider 取 openai（任意 OpenAI 兼容服务，需 embedding_base_url 与 embedding_api_key）或 local（本地 ONNX，需 research_model_dir）；模型与维度可用 embedding_model、embedding_dimension 覆盖。 | 选择远程或本地模式，本地模式需确认模型文件目录，远程模式需确认出网与凭据。 |
| Chat 模型策略文件 | 通过 python scripts/dev.py up --chat-model 叠加 infra/compose.chat-model.yaml 时，会把仓库内的模型策略 JSON 只读挂入 API 容器；代码按固定容器路径读取，不作为 .env 配置项。 | 确认是否需要该覆盖；需要时维护仓库内模型策略文件的内容。 |
| 网络可达性 | 应用容器通过 extra_hosts 解析 host.docker.internal，数据库、Redis 与对象存储均连接 .env 中填写的外部地址。 | 确认容器能访问这些外部地址，必要时调整 Docker 网络或代理设置。 |
| 附加功能 | Memory API、诊断 API 与本地研究接口不再使用开关，启动即挂载；本地研究与诊断接口需要 workspace/actor UUID，缺失时按未配置处理。 | 确认是否需要本地研究与诊断能力，需要时提供 workspace/actor UUID。 |

这些值没有从现有仓库或运行环境中确认，不能替你填写。密钥、密码不要发到聊天中。

## 不允许内嵌注释的文件

### apps/web/package.json

文件由 npm 按严格 JSON 解析，不能添加 // 或 /* */ 注释。

| 配置项 | 含义 |
| --- | --- |
| name、version、private | Web 包标识和发布属性。 |
| engines | 要求 Node 24.21.x、npm 11.19.x。 |
| packageManager | 指定 npm 11.19.0。 |
| scripts.dev | 执行 next dev --hostname 127.0.0.1，启动本机开发服务器。 |
| scripts.build | 执行 next build，生成生产构建。 |
| scripts.start | 执行 node scripts/start.mjs，启动生产 standalone server。 |
| scripts.typecheck | 执行 tsc --noEmit，只运行 TypeScript 类型检查。 |
| dependencies | Web 运行所需的 React/Next、界面组件、图表和 Markdown 解析依赖，版本固定。 |
| devDependencies | Tailwind/PostCSS、TypeScript 类型、Playwright 和构建工具，版本固定。 |

### apps/web/components.json

shadcn CLI 使用严格 JSON，不能写注释。

| 字段 | 当前值含义 |
| --- | --- |
| $schema | shadcn 配置 schema URL，用于描述此配置文件的结构。 |
| style、rsc、tsx | 组件样式方案，以及 React Server Components 和 TSX 开关。 |
| tailwind.config | 空字符串表示不使用独立 Tailwind config 文件。 |
| tailwind.css | Tailwind CSS 入口文件。 |
| tailwind.baseColor、cssVariables、prefix | 基础颜色、CSS 变量模式和 class 前缀。 |
| iconLibrary | 使用 lucide 图标。 |
| aliases | 组件、工具、UI、lib 和 hooks 的 TypeScript 路径别名。 |

### infra/images.lock.json

严格 JSON，由 scripts/verify_images.py 读取。不要在 JSON 中插入注释。

- platform 是预期镜像平台。
- python、node、postgres、redis 各自的 image 是本地 tag，digest 是 registry manifest 摘要，config_digest 是离线校验本地镜像 ID 的摘要。
- external_storage_validated 记录已验证外部存储服务的版本、镜像配置摘要和使用范围。

### packages/core/src/cr_core/sources/embedding.lock.json

严格 JSON，由 embedding runtime 读取。

- name、repository、revision 标识本地 ONNX embedding 模型来源和固定版本。
- dimension 是模型输出维度。
- files_sha256 是必须逐个匹配的模型文件 SHA-256 校验值，不是 API key。
- adapter_version 标识预处理/推理适配器版本。
- runtime 固定 ONNX Runtime、tokenizers、NumPy 版本和 CPU provider/线程数。
- input 固定最大 token/query 长度、截断、分窗、pooling 和 prefix 行为。

### 自动生成的 lock 与版本文件

- apps/web/package-lock.json 是 npm 解析出的完整依赖树，直接注释会破坏 JSON。修改 apps/web/package.json 后用 npm install 更新。
- uv.lock 是 uv 解析出的完整 Python 依赖树，修改 pyproject.toml 后用 uv lock 更新。
- apps/web/.nvmrc 是 nvm 读取的单行 Node 版本 24.21.0，不接受可靠的行内注释。

### apps/web/.npmrc

每一项均可写注释，设置含义如下。

| 配置 | 含义 |
| --- | --- |
| save-exact=true | npm 新增依赖时写入精确版本，不使用范围符号。 |
| engine-strict=true | Node 或 npm 版本不满足 package.json engines 时拒绝安装。 |
| audit=false | 安装时不自动发起 npm audit 请求。 |
| fund=false | 安装时不输出 funding 提示。 |

## 其他配置文件

- 根 pyproject.toml 说明 Python workspace、测试标记、ruff 范围和规则。
- apps/api、apps/worker、packages/core 下的 pyproject.toml 说明包元数据及运行依赖。
- alembic.ini、diagnostic-alembic.ini、memory-alembic.ini 分别指向主、诊断和记忆迁移目录。
- apps/web/tsconfig.json 使用 TypeScript 支持的 JSONC 注释说明编译选项。
- apps/web/next.config.ts 说明 standalone 构建、响应头和开发显示行为。
- .npmrc 说明 npm 精确版本、engine 校验和安装提示设置。
- infra/Dockerfile* 注释镜像选择、依赖安装、运行阶段和用户权限。
- .gitignore 注释本机文档、测试和辅助脚本的忽略规则，并为运行所需脚本保留例外。

本机 .env 的内容没有被读取或显示。
