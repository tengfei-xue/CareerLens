# S1 第一批验证记录

> 历史批次记录：当前进度、Git 结果和下一步以 [阶段 2 收口](STAGE2_CLOSURE_VALIDATION.md) 与 [四阶段计划](IMPLEMENTATION_PLAN.md) 为准。本文原始测试与当时限制保留。

后续第二批的正式模型、角色/RLS、迁移与回归记录见 [S1_BATCH2_VALIDATION.md](S1_BATCH2_VALIDATION.md)。下文保留第一批历史结果；当前开发入口以 LOCAL_DEVELOPMENT 和 ADR-0007 为准。

日期：2026-10-20。范围：正式工程骨架与本地运行环境。结论：正式打包、Web/API 构建启动、数据库迁移、Redis/Celery 和复用 MinIO 的真实集成路径通过。完整 S1、在线服务器拉取及可选独立 MinIO profile 未宣称通过。

## 实施与文件

- `pyproject.toml`、`uv.lock`、`.python-version`：正式 Python workspace 与独立可构建核心/API/worker 包；三个包采用 src layout，无 PYTHONPATH 补丁。
- `packages/core`、`apps/api`、`apps/worker`：配置、SQLAlchemy 连接、S3 客户端、FastAPI factory/request_id/错误契约/OpenAPI/健康检查，以及 Linux Celery 诊断任务。
- `apps/web`：独立 Next.js/TypeScript/npm lock，基础工作区页面，同源健康路由，standalone 生产构建与启动。
- `migrations`、`alembic.ini`：正式 baseline，pgvector extension、diagnostic 表及版本表；不提前实现身份或业务模型。
- `infra`：loopback Compose、外部 S3 override、离线 override、固定基础镜像及验证脚本、在线/离线 Dockerfile。Redis AOF，数据 bind mount 在项目 `.local/volumes`。
- `scripts/dev.py`：init/install/up/down/status/health/migrate/verify/test/build/api/web/regression 统一入口；`runtime_checks.py` 实际投递并核对任务和 S3；`regression.py` 保留 S0 边界测试；`prepare_offline.py`/`verify_images.py` 支持受限网络环境。
- `tests`：配置缺失、错误和 request_id、数据库不可用、真实队列/存储集成。`.gitignore`/`.dockerignore`/`.env.example`：保护配置、缓存及私人输入。
- README、docs 索引、NEXT_STAGE 增补第一批入口；本记录、LOCAL_DEVELOPMENT、ADR-0006 记录范围、命令与限制。原用户文档正文及 S0 源码/证据保留。

## 版本及选择

| 组件 | 版本 / 用途 |
| --- | --- |
| Python / uv | 3.13.2 / 0.11.14，沿用 S0 |
| FastAPI / Pydantic | 0.146.0 / 2.14.1，沿用 S0 |
| SQLAlchemy / Alembic | 2.1.5 / 1.20.0，沿用 S0 |
| LangGraph / checkpoint / postgres saver | 1.2.16 / 4.3.0 / 3.2.0，沿用 S0，用于后续工作流及现有回归 |
| psycopg / pool / pgvector client | 3.3.6 / 3.3.3 / 0.5.1，沿用 S0 |
| PostgreSQL / vector extension | 16.14 / 0.8.2，容器内实际 SQL 确认 |
| Uvicorn / pydantic-settings | 0.54.0 / 2.16.0，新增 ASGI 启动与环境配置 |
| Celery / redis Python / Redis server | 5.6.3 / 6.4.0 / 7.4.2，真实 Linux worker 与独立认证 broker |
| boto3 | 1.43.115，S3 接口；连接现有 MinIO，不需要应用获得管理员凭据 |
| Node / npm | 24.21.0 / 11.19.0，沿用已有 Node 基线并实际构建 |
| Next.js / React / React DOM | 16.4.2 / 19.3.1 / 19.3.1，独立 Web 工程 |
| TypeScript / Node types | 5.9.3 / 24.10.1，保守采用稳定 TS5，types 与 Node24 对应 |
| pytest / Ruff / Hatchling | 9.1.1 / 0.17.1 / 1.32.4，测试、静态检查、包构建 |
| 复用 MinIO | RELEASE.2022-01-04T07-41-07Z，用户已有容器，未重启、替换或改配置 |

新增直接依赖均精确固定，传递版本和哈希在 uv.lock/package-lock.json。新解析最初提升了 httpcore2/httpx2/jsonpatch/jsonpointer/uuid-utils；最终约束回 S0 的 2.14.0/2.14.0/1.35/3.3/0.17.1。最终比较两个 Python 锁文件，共用依赖无版本变化。没有引入解析器、Embedding 或模型 SDK 的业务实现。

基础 Python/Node/Postgres/Redis 镜像的 registry digest 与 Linux/amd64 config ID 在 `infra/images.lock.json`。已有 MinIO 2022 的 config ID 单独记录；可选独立 MinIO 2024 镜像仅执行过 `--version`，不是本次集成对象。

## 实际运行

本机 Windows 11，服务器 Linux/amd64，Docker Engine 27.0.3、Compose 2.28.1。服务器用户指定的项目目录最初为空；写入源码、配置、缓存和专用数据库/Redis 数据均限定在授权目录。Docker 的镜像/容器由现有 daemon 管理，没有改系统 DNS、安装 WSL/Docker、改其他项目配置、清理其他镜像/容器或删除用户数据。

| 检查 | 实际结果 |
| --- | --- |
| 干净正式依赖环境 | 根 `.venv` 新建，uv lock/sync --locked 成功，三个包构建/安装成功；S0 .venv 未改 |
| Web 锁安装及生产构建 | npm package-lock 生成；npm ci、npm run build 和 typecheck 成功；Windows 与 Linux 离线容器均构建 |
| API / Web 启动 | Windows API factory 与 standalone Web 成功启动；Linux 非 root API/worker/Web 启动并达到 healthy |
| 本机基础测试 | Ruff check/format 通过；pytest 2 passed、1 integration deselected。最后 XML 为忽略的 `.local/s1/unit.xml` |
| Linux 测试 | 独立诊断容器运行 `CR_RUN_INTEGRATION=1`，3 passed、0 skipped、0 failed；包括真实基础设施测试，XML 位于服务器 `.local/s1/linux-tests.xml` |
| 数据库 | PostgreSQL 16.14 / pgvector 0.8.2，SELECT/健康检查成功；正式表仅 alembic_version、infrastructure_checks |
| 正式迁移 | Windows 独立空 cluster 和 Linux Compose 专用空库均 upgrade 成功；重复 upgrade 无新增表或 revision 变化，revision=0001_runtime_baseline；统一 migrate 入口实际执行 |
| 真实 Celery 投递 | 无 eager：success → PostgreSQL succeeded/attempts1 + Celery SUCCESS；retry_once → succeeded/attempts2 + SUCCESS；fail → failed/attempts1 + FAILURE。失败是预期注入并验证，不是被吞掉 |
| MinIO 复用 | 创建 CR 专用私有测试桶和独立受限身份；只允许诊断前缀。对象 PUT/GET/DELETE 往返成功；访问另一桶、写入前缀外均 AccessDenied；列桶只返回授权桶 |
| 服务 HTTP | /health/live、/health/ready、/openapi.json、Web /、Web /api/health 均 HTTP200；通过 SSH 回环隧道从本机再次访问成功 |
| 真实数据库故障 | 停止 CR 专用 Postgres：API live=200、ready=503/DATABASE_NOT_READY、Web健康=503/API_NOT_READY；恢复数据库后 ready/Web恢复200 |
| S0 恢复回归 | 最终依赖下 27 passed、0 failed、0 skipped（20 次硬退出窗口、interrupt 重执行、真实本地 HTTP UNKNOWN/回查边界）；独立空库重复迁移探针 exit0。仅临时副本写新结果，原 S0 hash 保持 |
| 隐私与端口 | CR 新增 3000/8000/55433/56379 仅 127.0.0.1；SSH 本机转发也只绑定 127.0.0.1；没有新增 MinIO 监听或公网入口 |
| 统一停止与重启 | down 删除且仅删除 cr-s1 容器/网络，现有 MinIO 持续 Up 3 weeks；随后 up 重建本项目并完成健康/真实任务验证，数据保留 |
| 秘密隔离 | 随机 .env、管理员一次性操作的输入、密码、测试 DSN 均不写业务源文件/公开结果；项目 .local 和配置被 Git/Docker 忽略；正式 API 错误与日志无合成 DSN 回显 |

核心运行命令见 [LOCAL_DEVELOPMENT.md](LOCAL_DEVELOPMENT.md)。服务器实际路径采用 `python3 scripts/dev.py up/health/migrate/verify/down --offline --external-storage`，离线 build 使用 `docker build --network none`。新建测试库及诊断行保留，不自动 DROP/清空；运行检查不会处理真实用户资料。

交付状态：服务器 CR 栈保留运行且 healthy，迁移/存储检查容器正常 exit0，现有 MinIO 保持原容器运行；Windows 本轮启动的 API、Web 和独立 S1 原生数据库已停止，数据保留。服务器 `.local/s1/verification.json` 保存真实任务结果、非 root 身份/回环发布端口，应用日志匹配本批实际秘密的次数为 0；这不是完整安全审计。

## 失败、修复及未验证项

1. Windows 无 Docker/WSL，不能本地证明 Linux 队列；用户提供现有服务器后进行实际容器验证，没有换栈或用 Windows eager/Redis PING 替代。
2. 服务器域名解析/镜像拉取超时，在线 Docker pull 75 秒超时退出；未改 DNS。联网机器下载公开固定镜像及 wheels/npm cache，经 digest/config ID 校验传入后以完全禁网 build 成功。在线服务器路径仍未测通。
3. MinIO registry 候选匿名访问返回 401，下载 mc 返回 410，未得到镜像或启动新实例。用户要求复用后使用现有服务；用户授权创建独立桶和受限凭据。管理操作通过一次性独立工具依赖执行，不增加生产依赖或保留管理员凭据。
4. MinIO 列桶测试最初错误地预期整个 API 返回 AccessDenied；现有 2022 版本返回过滤后的授权桶。复核实际可见桶只有 CR 桶，并对其他桶请求和超前缀写执行拒绝断言后通过；未扩大权限来让测试通过。
5. 初始离线 uv sync 无法用 find-links 填补 uv.lock 固定 URL 的缺失 cache；改为 uv export --locked 的哈希 requirements，离线 uv pip install --require-hashes 后构建 workspace 包，实际成功。
6. Compose --wait 首轮将没有成功完成依赖的 storage-init 正常 exit0 视为失败；补充 API 对 storage-init 的 service_completed_successfully 依赖后统一 up 正常。外部存储入口进一步使用只读桶核对，不创建现有服务资源。
7. S0 回归首轮复制遇到旧 `.local-test-*` 目录访问限制；改为明确源目录/文件白名单，不碰这些原目录。最终回归通过。
8. Web 首次用 next start 提示 standalone 应直接启动 server.js；改为 npm start 的专用脚本复制静态资源并仅回环启动，真实访问200。一次手写 SQL 诊断命令引号错误已纠正，实际版本由 SQLAlchemy 查询确认。格式检查发现的新文件排序/格式问题均修复后重跑通过。

现有 MinIO 年代较旧且原有服务监听由服务器既有配置决定；本批没有改变它的暴露或替它通过生产安全审核。新 CR 端口的回环限制已验证。可选独立 MinIO profile、在线 registry 路径、真实模型事实评测、并发 worker 恢复/租约、RLS/OIDC/上传、完整 CI/漏洞扫描及公网 TLS/备份恢复均不在本批已通过范围。

## Git 与下一批

开始时 master 尚无 commit，已有大量用户暂存、未暂存和未跟踪文件。保存本地文件哈希和 index 条目作为核对基线；原暂存条目保持原 blob，原已有文件只追加 `.gitignore`、README 和文档入口更新，S0 源码及历史证据没有改动。未执行 git add/commit/push/reset/clean；新增文件已有部分暂存状态，交由用户审查，不提交既有工作。没有虚报 Commit 或 Push。

本批结束后停止。建议下一批先实现正式 workspace/membership/来源版本最小模型和 Alembic 约束、受限数据库角色/RLS，再冻结身份/OIDC/CSRF 和分页契约；之后接私有文件基础及 CI 门禁。求职 Agent、RAG、报告和长期记忆继续按既定 S2-S8，不在本批自动开展。
