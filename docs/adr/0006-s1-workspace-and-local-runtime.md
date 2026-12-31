# ADR-0006：S1 正式打包与隔离运行基础

日期：2026-10-20。状态：第一批采用；完整 S1 尚未完成。

用户授权第一批骨架、依赖锁、运行环境与回归入口；不实现登录、空间权限、上传或研究逻辑。

采用 uv workspace：cr-core、cr-api、cr-worker 各自 src layout 和构建元数据；API/worker 只依赖 core，核心不反向依赖传输层。Next.js 是独立 npm 工程。保留 S0 主版本及所有共用传递依赖的已验证值，新增组件用途和版本见 S1_VALIDATION。没有复制 S0 探针为生产实现；回归入口在隔离临时副本中保留原测试。

本地 Compose 为模块化单体 API + worker，不创建微服务。正式 baseline 仅安装 pgvector 并建 infrastructure_checks，合成 Celery 正常、retry、failure 的结果写 PostgreSQL，Redis 是 broker/result transport。业务的 Outbox、任务状态、租约/fencing、UNKNOWN 操作台账仍按 S4 实现，诊断代码不宣称生产任务一致性。

主机 Windows 无 Docker/WSL，用户授权使用已有 Linux Docker 服务器和唯一项目目录。服务器 DNS/在线拉取失败，使用联网主机获取的固定 manifest/blob、校验过的 Linux/amd64 镜像与离线 wheels/npm cache。离线 Python 构建使用 uv.lock 导出的哈希 requirements；联网构建仍 uv sync --locked。两者共享正式源码和入口；镜像锁、离线 Dockerfile 与复现说明纳入工程，缓存不纳入 Git。

用户明确要求复用服务器已有 MinIO，且当时授权创建 CR 独立测试桶和受限凭据，因此采用 external-storage override，既有容器和其他桶不变。专用身份只访问 CR 桶的诊断前缀，实际拒绝越桶和越前缀访问；应用不获得管理员凭据。历史上曾保留未完整集成验证的 local-storage profile；2026-10-22 按用户再次明确的“只能使用服务器现有 MinIO”要求移除该 profile 和候选镜像，默认配置也只连接现有服务及既有 `cr-s1-local-e41d9ed6cf` 桶。复用不代表旧 MinIO 版本或既有公网绑定通过了生产安全验收。

CR 新增端口均绑定 127.0.0.1；数据 bind mount 在项目 `.local/volumes`，用户指定目录外不写项目文件/服务配置。秘密随机生成到忽略的 .env，实际资料不进入工程或测试。没有域名、TLS/公网部署、系统安装或付费模型调用。

Git 在开始时是 unborn master，已有大量暂存/未暂存用户改动。本批不执行 add、commit、push、reset，保留原暂存条目；工具产生的新增暂存条目不擅自移除。开发交付是可审查文件和真实验证记录，提交由用户后续审查决定。
