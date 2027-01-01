# CareerLens

> 面向技术求职者的个人研究 Agent，帮助整理岗位要求、能力差距和可追溯的技术研究结果。

## 项目简介

CareerLens 是一个个人求职研究工作台。用户可以导入个人经历和职位描述，审阅岗位要求与能力诊断结果，再创建研究任务并查看带来源引用的报告。系统还提供岗位比较、资料收藏和面试准备日程。

项目由 Web 工作台、FastAPI、后台 Worker 和共享领域包组成。数据保存在 PostgreSQL，异步任务通过 Redis/Celery 派发，资料原文使用外部提供的 S3 兼容对象存储。

## 核心功能

- 管理个人资料和简历经历
- 解析、保存和比较目标岗位
- 跨设备记录岗位进度，在「我的岗位看板」查看投递后面试情况、轮次通过率和录用岗位数
- 按面试轮次复盘，汇总自己填写的未通过原因，将反复提及的练习加入每日安排
- 按看板状态比较岗位、保存诊断快照，并将共同短板批量加入每日安排
- 创建研究任务、查看执行状态与报告
- 接收站内报告完成提醒、回读原文引用、导出报告
- 管理学习资料，按目标日期、每日时长、每周上限和优先级预览并确认练习排期
- 支持本地账号登录：注册、登录、找回密码与可撤销会话均由后端实现

## 技术栈

| 技术 | 版本 | 用途 |
| --- | --- | --- |
| Python | 3.13 | API、Worker 与共享领域逻辑 |
| FastAPI / Pydantic | 依赖锁定文件 | HTTP API 与数据校验 |
| LangGraph | 1.2.16 | 研究工作流 |
| SQLAlchemy / Alembic | 依赖锁定文件 | 数据访问与数据库迁移 |
| PostgreSQL / pgvector | Compose 镜像固定版本 | 业务数据与向量检索 |
| Celery / Redis | 5.6.3 / Compose 镜像固定版本 | 后台任务 |
| Next.js / React / TypeScript | 依赖锁定文件 | Web 工作台 |
| Docker Compose | v2 | 本地多服务运行 |

Python 和前端精确依赖版本分别记录在 `uv.lock` 与 `apps/web/package-lock.json`。

## 系统架构

```mermaid
flowchart LR
    Web[Next.js Web] --> API[FastAPI]
    API --> DB[(PostgreSQL + pgvector)]
    API --> Redis[(Redis)]
    DB --> Dispatcher[Dispatcher]
    Dispatcher --> Redis
    Redis --> Worker[Celery Workers]
    Worker --> DB
    API --> S3[S3 compatible storage]
    Worker --> S3
```

## 项目结构

```text
CareerLens/
├── apps/
│   ├── api/          FastAPI 应用
│   ├── web/          Next.js 工作台
│   └── worker/       Celery Worker 与任务派发
├── packages/core/    共享领域逻辑、数据访问和研究工作流
├── migrations/       数据库迁移
├── infra/            Dockerfile 与 Compose 配置
├── scripts/          本地开发、迁移和运行检查入口
├── .env.example      环境变量模板
├── pyproject.toml    Python 工作区配置
└── uv.lock           Python 锁定依赖
```

## 本地运行

当前认证、Cookie/CORS、密钥备份、迁移和反向代理要求见
[部署与运行](docs/DEPLOYMENT.md)。旧阶段文档中的 OIDC 和固定身份配置不再适用。

### 环境要求

- Git
- Python 3.13
- uv 0.11.14
- Node.js 24.21.x 与 npm 11.19.x
- Docker Engine 与 Docker Compose v2
- 可由容器访问的 S3 兼容对象存储、专用桶及受限凭据

### 启动步骤

1. 克隆仓库并进入目录。

   ```bash
   git clone https://github.com/tengfei-xue/CareerLens.git
   cd CareerLens
   ```

2. 复制配置模板，并按实际环境填写。

   ```bash
   cp .env.example .env
   ```

   PostgreSQL、Redis 与对象存储由外部环境提供，`.env` 中需填写这些服务的连接地址与受限凭据，以及认证模式、模型服务等按需配置项。模板中地址、凭据与 UUID 类值留空，类型化字段带安全默认值，请对照 [.env.example](.env.example) 逐项填写。不要提交实际的 `.env`。

3. 安装 Python 与 Web 依赖。

   ```bash
   python scripts/dev.py install
   ```

4. 使用 Docker Compose 构建并启动服务。

   ```bash
   python scripts/dev.py up
   ```

   命令会构建并等待 Compose 服务就绪，然后运行脚本中的运行检查。Compose 将 Web 绑定到 `127.0.0.1:3000`，API 绑定到 `127.0.0.1:8000`。PostgreSQL、Redis 与对象存储不在本 Compose 中启动，请确认 `.env` 中的连接地址可达。

5. 查看服务状态并检查健康状态。

   ```bash
   python scripts/dev.py status
   python scripts/dev.py health
   ```

停止服务：

```bash
python scripts/dev.py down
```

## 配置说明

配置模板位于 [.env.example](.env.example)，本地实际配置写入被 Git 忽略的根目录 `.env`。启动前至少需要配置 Compose 使用的数据库、Redis 和对象存储变量。认证模式、模型服务和向量化服务按需配置。生产环境必须使用安全的认证和传输配置，不要启用仅供本机回环调试的例外选项。

在“设置 → 模型配置 → 平台默认”查看对话模型、检索模型及面试模型策略。普通来源研究使用检索配置，模型版面试方案还需要匹配的预算策略和用户确认。配置项见[模型与检索配置](docs/DEPLOYMENT.md#普通研究的检索模型)。使用七牛 1214 时可运行 `uv run python scripts/preparation_budget.py preview` 预览[面试预算](docs/preparation-model-configuration.md)。

## 数据库

默认数据库名为 `cr_local`。迁移由 `scripts/bootstrap_database.py` 调用 Alembic 执行，迁移文件位于 `migrations/`。数据库包含工作区与成员、个人资料和岗位版本、来源及片段、研究任务与执行记录、报告和引用等数据。

## API

API 服务默认在本地 `http://127.0.0.1:8000` 提供服务。FastAPI 文档入口为：

- Swagger UI：`http://127.0.0.1:8000/docs`
- ReDoc：`http://127.0.0.1:8000/redoc`
- OpenAPI JSON：`http://127.0.0.1:8000/openapi.json`

## 核心实现

- 研究工作流由 LangGraph 执行，检查点保存在 PostgreSQL。
- 研究任务通过数据库 Outbox 和 Dispatcher 投递给 Celery Worker。
- 来源片段支持全文与向量检索，并在报告引用中保留来源定位信息。
- 数据访问按工作区上下文隔离，数据库迁移维护相关结构和策略。

## Docker

本地多服务配置位于 [infra/compose.yaml](infra/compose.yaml)。后端镜像由 Compose 使用 [infra/Dockerfile](infra/Dockerfile) 构建，前端镜像使用 [apps/web/Dockerfile](apps/web/Dockerfile) 构建。对象存储由外部提供。

## License

当前仓库没有 License 文件。
