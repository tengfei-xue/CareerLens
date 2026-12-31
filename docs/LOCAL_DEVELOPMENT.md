# 本地开发与人工验收

> 当前部署和认证契约以 [部署与运行](DEPLOYMENT.md) 与源码为准。本页后半部分保留
> 历史阶段记录；其中 OIDC、固定 `research_workspace_id`/`research_actor_id`、
> 无 Cookie 请求和旧迁移版本号均已失效。

## 本机人工验收

使用当前开发分支启动 Windows 上的 Web 和 FastAPI，连接已准备好的 CR 专用测试中间件。真实任务需要同一测试环境的 PostgreSQL、Redis、Linux Celery Worker、派发器和专用对象存储。对象存储使用 CR 专用实例和桶。后续各节记录历史 S1 运行过程，字段及版本以本节和当前源码为准。

### 配置位置

| 修改位置 | 需要配置的内容 |
| --- | --- |
| 当前 checkout 根目录的忽略文件 .env | CR_DATABASE_URL 使用受限 cr_app 账号，CR_MIGRATION_DATABASE_URL 使用同一测试库的管理员账号，仅供迁移使用。CR_REDIS_URL 指向专用测试队列。 |
| 同一 .env | CR_S3_ENDPOINT、CR_S3_BUCKET、CR_S3_ACCESS_KEY、CR_S3_SECRET_KEY、CR_S3_REGION。容器使用 CR_S3_ENDPOINT_INTERNAL 时，需验证容器视角同样可达。 |
| 浏览器身份 | 注册后通过本地账号接口登录。API 始终要求 Redis 会话 Cookie，不再读取固定 workspace/actor 环境变量。开发地址为 `http://127.0.0.1:3000` 与 `http://127.0.0.1:8000`。 |
| Next.js 终端环境或 apps/web/.env.local | 使用 `NEXT_PUBLIC_API_ORIGIN=http://127.0.0.1:8000`。修改后重启或重新构建 Web。 |
| 模型环境和密钥 | 从受保护环境读取 `CR_CHAT_MODEL_PROVIDER`（默认 `qiniu`）和 `CR_MODEL_CREDENTIAL_KEY`；API 与 Worker 必须共用同一个主密钥才能保存和解开用户自己的模型 Key。没有个人 Key 时，Worker 回退读取所选路由的环境密钥（七牛云为 `QINIU_API_KEY`）。受保护策略文件固定挂载到 `/run/secrets/cr-preparation-model-policy.json`，不通过环境变量覆盖路径。默认模型为七牛云 `deepseek/deepseek-v4.1-flash-1017`，路由与密钥管理见 [准备模型配置](preparation-model-configuration.md)。修改适配器、提示词或载荷构建代码后，先运行 `python scripts/update_model_policy_hashes.py <策略文件>` 重签策略哈希，否则真实任务会以 `preparation_model_unavailable` 失败关闭。 |
| 登录与正式环境 | 使用同源 HTTPS 发布，保持 Host/Origin 一致；恢复密钥与数据库同时备份。详见 [部署与运行](DEPLOYMENT.md)。 |

根目录的 [.env.example](../.env.example) 列出配置字段。Git 跟踪示例文件。实际配置由使用者保存在本机的忽略文件和系统环境变量中。

### 启动与检查

配置就绪后，从同一 checkout 根目录分别打开两个终端。

~~~powershell
# 终端一
uv run --locked python scripts/dev.py api
~~~

~~~powershell
# 终端二
python scripts/dev.py web
~~~

### 后端测试的隔离服务

后端测试默认拒绝连接运行时数据库和 Redis；未注入测试连接时会整体跳过。本机可用专用实例：

~~~powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test_services.ps1
~~~

脚本会启动 `127.0.0.1:54341` 的测试 PostgreSQL 与 `127.0.0.1:6390` 的临时 Redis（不落盘），并打印所需环境变量。已在监听的端口会跳过，重复执行是安全的。`CR_DB_TEST_APP_PASSWORD` 从 `.local/test-db.env` 读取，不要提交到仓库。

可执行文件按以下顺序查找：`-PgCtl` / `-RedisServer` 参数，然后是环境变量 `CR_PG_BIN`（PostgreSQL 的 bin 目录）/ `CR_REDIS_SERVER`（redis-server 可执行文件），最后是 PATH。

需要常驻时，加 `-Install` 为当前用户注册登录计划任务 `CR-TestServices`。该任务在每次登录时启动这两个实例，不需要管理员权限；注册时会把解析出的绝对路径写进任务参数，不依赖登录时的 PATH。用 `-Uninstall` 移除该任务，已在运行的实例不受影响。

~~~powershell
$env:CR_PG_BIN = "<PostgreSQL bin 目录>"
$env:CR_REDIS_SERVER = "<redis-server.exe 路径>"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test_services.ps1 -Install
~~~

打开 [本机验收入口](http://127.0.0.1:3000)。先检查 [API 存活](http://127.0.0.1:8000/health/live) 和 [API 就绪](http://127.0.0.1:8000/health/ready)。存活返回 200 只覆盖进程。就绪返回 200 才表明当前 API 可连接数据库，并且 Alembic 版本与源码基线严格一致。

1. 导入简历并确认个人背景，在目标岗位页确认求职方向。查看牛客查找状态和结果，保存岗位，再打开能力差距。也可手动录入及归档岗位。
2. 从目标岗位设置面试准备，填写产出物和时间预算，审阅计划并开始执行。查看执行状态，处理补充问题，再打开真实报告、引用及用量回读。
3. 查看学习资料、收藏、准备计划和提醒，确认刷新后读取的是已保存结果。用手机视口复核导航、表单和抽屉。
4. 注册本地账号、保存恢复码、退出并重新登录；验证错误密码、会话过期、账号切换和密码恢复。恢复码必须在 Redis 重建后仍可使用。

## 历史 S1 运行记录

本批为模块化单体工程及隔离开发环境，不是公网部署。根目录 `uv.lock` 管理正式 Python workspace，S0 保留其独立锁。Node 使用 24.21.0 / npm 11.19.0，Python 使用 3.13.2 / uv 0.11.14；Linux/amd64 Docker Engine 27.0.3 / Compose 2.28.1 已实测。Windows 可安装源码依赖、构建并启动 Web/API；Celery 运行在 Linux 容器。

## 目录与边界

| 路径 | 职责 / 导入 |
| --- | --- |
| `packages/core/src/cr_core` | 配置、SQLAlchemy 连接、S3 客户端；共享基础设施，不依赖 API/worker |
| `apps/api/src/cr_api` | FastAPI 应用工厂、健康检查、错误契约、request_id；依赖 cr_core |
| `apps/worker/src/cr_worker` | Celery 入口、独立岗位发现队列、基础设施诊断和受控研究 run；依赖 cr_core |
| `apps/web` | 独立 Next.js App Router / TypeScript，npm 锁独立管理 |
| `migrations` | 0001–0008 基础设施/来源/检索/任务/Outbox，0009/0010 checkpoint 写入及删除 fencing，0011 对象摘要绑定，0012 模型台账结构与 R1a 拒绝门禁 |
| `scripts` / `tests` / `infra` | 统一入口、验证、容器；S0 仅由独立回归入口引用 |

`uv sync --locked` 安装三个 workspace 包，导入路径不依赖修改 PYTHONPATH。API 和 worker 共用核心包，没有新建微服务或复制 S0 为业务代码。正式模型和空间隔离见 [ADR-0007](adr/0007-workspace-rls-and-source-schema.md)。应用使用受限 cr_app，迁移另用管理员；本批不包含身份登录接口。

## 安装与配置

Web 使用同源或回环开发 API，浏览器请求必须携带登录会话 Cookie。生产拓扑见
[部署与运行](DEPLOYMENT.md)。

在 checkout 根目录执行（Python/uv/Node/npm 为前置条件，联网获取公开依赖）：

```sh
python scripts/dev.py init
python scripts/dev.py install
python scripts/dev.py test
python scripts/dev.py build
```

`init` 随机生成本地数据库/Redis 凭据，已有 `.env` 原样保留；MinIO 地址和受限业务凭据留空，须配置服务器现有服务，桶固定沿用既有 `cr-s1-local-e41d9ed6cf`，不生成存储账户。Linux 文件权限为 0600，Windows 应保留当前用户文件 ACL；不要把 .env 上传 Git 或贴进日志。`.env.example` 不能作为真实凭据。`install` 等价于根目录 `uv sync --locked` 和 `apps/web` 内的 `npm ci`；Web build 为生产构建并执行 TypeScript 检查。uv 的跨磁盘 hardlink 回退警告不影响安装，可设置 `UV_LINK_MODE=copy`。

### 本地账号与恢复密钥

注册、登录、退出和密码恢复均由本地账号接口处理。会话与登录尝试数据保存在 Redis；
账号记录在 PostgreSQL；恢复码 HMAC 密钥在 `recovery_key_file` 指定的持久密钥环中。
不要把恢复密钥复制到 Redis，也不要只备份数据库。

密钥权限、多个 API 副本共享、备份和轮换步骤见
[部署与运行](DEPLOYMENT.md)。旧部署首次升级时，必须保留 Redis 旧密钥直到密钥环
已经生成并完成备份。

### 第二批数据库角色与迁移

全新 `init` 生成独立 CR_APP_DATABASE_PASSWORD；CR_DATABASE_URL 使用 cr_app，CR_MIGRATION_DATABASE_URL 使用专用数据库管理员。Compose 只给 migrate 容器传递管理连接，API/worker/storage-init 不加载整份 .env。已有第一批 .env 不自动覆盖，需要保留管理员密码，并手动添加应用随机密码及两个连接；不要直接把 postgres/cr_local 管理账号作为应用账号。

使用现有本机 PostgreSQL 时，先确认 `pg_available_extensions` 包含 vector（已验证版本 0.8.2），准备一个 CR 专用空数据库。仅有 PostgreSQL 安装不代表 pgvector 可用；不要把不兼容的 DLL 复制进安装目录。管理员连接用于建表/扩展/角色，应用连接的主机、端口和数据库名称必须与其一致。

本机 Windows PostgreSQL 16.15 的扩展补装已验证：用户提供的 `pgvector_pgsql_windows-0.8.6_16.zip` 是第三方编译仓库的合集，实际选用内层 `zip/0.8.2/vector.v0.8.2-pg16.zip`（Windows x64）。外层压缩包名称不等于要安装的扩展版本。安装只把该内层包的 `lib/vector.dll`、`share/extension/vector.control` 和版本 SQL 文件放入 PostgreSQL 的对应目录，不把整个仓库放进 share/extension，也不覆盖冲突文件。不需要为了添加这些文件重启服务；目标安装目录需要 Windows 管理员写权限。

该机器的安装根目录是 `D:\soft\PostgreSQL\exefiles`，共添加 39 个运行文件；第三方包出处和哈希见第二批验证记录。安装后 `pg_available_extensions` 能列出 vector/0.8.2；真正的 `CREATE EXTENSION` 由 CR 专用数据库的 0001 Alembic 迁移执行。扩展按数据库启用，未向用户既有业务库或 postgres 维护库执行 CREATE EXTENSION。

在忽略的 .env 中配置 CR_DATABASE_URL（cr_app+随机密码）、CR_MIGRATION_DATABASE_URL（管理员），以及原有队列/S3 配置，再执行：

```sh
uv run --locked python scripts/bootstrap_database.py
uv run --locked alembic upgrade head
uv run --locked alembic check
```

bootstrap 验证/创建受限 cr_app 并迁移；已存在角色不重设密码。0012 同时要求专用 `cr_model_ledger_executor` NOLOGIN/NOINHERIT 角色，无应用成员关系、所有权或绕过 RLS 权限；bootstrap 检查不兼容角色后直接拒绝，不自动扩大权限。迁移管理员必须能建角色并变更函数 owner。它只用于明确授权的 CR 数据库，会撤销该库 PUBLIC 的 CREATE/TEMPORARY 和 public schema 的 PUBLIC 权限，不要对共享业务库运行。迁移顺序 0001 → 0002 → 0003 → 0004 → 0005 → 0006 → 0007 → 0008 → 0009 → 0010 → 0011 → 0012，重复 upgrade 安全；不会创建认证用户、登录接口或上传逻辑。研究任务、checkpoint、报告和新台账表同样启用 FORCE RLS；没有有效成员的事务默认不可见。身份和成员记录仅由受控管理/测试初始化，本批没有提供管理员 HTTP 后门。

若用 Compose，新建环境执行 `dev.py up` 的 migrate 步骤会运行同一个 bootstrap。已有数据库应在计划好的本地维护窗口同步更新应用与 schema；当前 readiness 要求精确的 `0012_model_operation_ledger` revision 和 cr_app，不能混用旧应用。0006 增加模型/向量和 ready 完整性约束；0007/0008 增加研究任务、checkpoint、报告和 Outbox 租约；0009/0010 为 checkpoint 写入及删除绑定运行 lease/fencing；0011 锚定来源对象摘要。0012 仅建立台账和拒绝边界，旧任务标记默认 false；标记任务或不支持的图版本在任何来源/模型/存储客户端创建前被拒绝，数据库也拒绝其报告和成功终态。新表运行身份只读，唯一验证函数不发放发送许可；PREPARED 之后的状态、消费、结算、撤销更新均未开放，不能按完整协调器使用。详见 [R1a](validation/S3-MODEL-LEDGER-01-R1a.md)。本轮没有部署到宿主现有业务栈，不自动迁移服务器运行库或 downgrade。

### 受控本地研究任务

迁移到 0008 后，由操作者在 API/CLI 进程环境提供已由管理员初始化且处于有效成员状态的主体：`CR_RESEARCH_WORKSPACE_ID`、`CR_RESEARCH_ACTOR_ID`。任务不接受请求或命令行身份覆盖。Compose 中独立 dispatcher 进程使用 `CR_DISPATCHER_WORKSPACE_ID`、`CR_DISPATCHER_ACTOR_ID` 建立受限 `cr_app` workspace session；这两个值须指向负责本地研究任务的有效成员，且与 API 服务身份一致。dispatcher 每次 claim 一个 Outbox 事件，空队列每秒轮询；数据库/发送错误后等待 5 秒。发送网络调用在 claim 事务外执行，发送失败释放 claim 并设置 5 秒重试时间；若进程在发送或确认窗口崩溃，30 秒 claim lease 到期后可重新投递。可能重复投递，worker 的 run lease/fencing 负责拒绝旧代次，不承诺 exactly-once。也可用 `uv run --locked python -m cr_core.research.cli dispatch --once` 做一次受控人工投递；Compose 正常运行时无需该命令持续派发。报告适配器目前是确定性原文复制，不代表 LLM 研究生成能力；worker 还需配置 `CR_RESEARCH_MODEL_DIR` 指向已验证的本地模型，否则任务以 `model_unavailable` 明确失败。真实 DB/worker 进程回归需要专用 `CR_DB_TEST_ADMIN_URL`、`CR_DB_TEST_APP_PASSWORD` 和隔离 Redis；凭据未提供时不能声称集成通过。

阶段 3 API 的本地单主体例外见 [ADR-0010](adr/0010-controlled-local-research-api.md)。默认关闭；仅在当前进程由 `scripts/dev.py api` loopback 启动，或使用仓库 Compose（Web/API 宿主端口均绑定 127.0.0.1）时，操作者才可显式配置 `CR_LOCAL_RESEARCH_API_ENABLED=true` 并提供上述服务端 UUID。写请求只接受 `http://127.0.0.1:3000` 的精确 Origin 和 same-site/same-origin Fetch Metadata。不能用于公网、反向代理、多用户、共享服务或自定义端口映射；这些场景仍需要正式应用鉴权。启用此 API 不代表 DB 集成或 DELETE fencing 回归已通过。

真实隔离/约束测试在指定 PostgreSQL **实例内新建随机测试库**，不修改既有业务数据库。测试账号是 cr_app 的真实 LOGIN，非 SET ROLE 超级用户。管理员须有 CREATE DATABASE/ROLE 权限，已有 cr_app 时必须使用其正确密码；结果库保留，不自动 DROP。环境变量由本地秘密管理或忽略配置注入，勿在命令行填明文密码：

```sh
# Inject CR_DB_TEST_ADMIN_URL and CR_DB_TEST_APP_PASSWORD into process environment.
python scripts/dev.py database-test
```

缺少上述变量时统一入口报错；直接运行 pytest 而没有管理员变量时会明确 skipped，不能据此宣称数据库集成通过。完整会话代码及信任边界见 [ADR-0007](adr/0007-workspace-rls-and-source-schema.md)，实际结果见 [S1_BATCH2_VALIDATION.md](S1_BATCH2_VALIDATION.md)。

### 来源封存与激活升级（0004 / 0005）

先停止当前本地应用写入，在维护窗口执行上面的 bootstrap / upgrade head / alembic check，再启动匹配 0005 的应用；不会自动操作系统服务或已有 .env。0004 锁 sources/source_versions/chunks，回填既有 ready 的 published_at。active 指向非 ready 的历史异常会使迁移失败并回滚，先审查处理数据，不要绕过约束。

先构建版本和 chunks，再把 index_status 设为 ready，最后切换 active_version。发布后不能追加、删除重建或退回 indexing；新解析创建新版本。取消激活后可以 tombstone，但本次不提供物理清理系统。完整并发/角色边界见 [ADR-0008](adr/0008-source-publication-seal.md)，本次验证见 [阶段 2 收口](STAGE2_CLOSURE_VALIDATION.md)。

0005 额外锁 sources/source_versions 检查既有 active→非 ready/未发布异常，发现则完整回滚，需先审查处理而非自动修复。tombstone 始终锁所属 source 行，避免 REPEATABLE READ 旧快照漏检新激活；40001/40P01 必须回滚整个事务，当前基础层不自动重试。未来业务可先锁 source 再改版本以保持一致顺序。实测与锁顺序见 [ADR-0009](adr/0009-source-activation-tombstone.md)。

### 复用已有 MinIO / S3（本批服务器实际路径）

唯一支持的存储路径是复用服务器现有 MinIO 和既有 CR 桶 `cr-s1-local-e41d9ed6cf`，不另建、替换或升级 MinIO，不另建桶。在忽略的 `.env` 中配置现有受限身份和实际可达地址。下面的回环/host-gateway 地址仅适用于应用与现有 MinIO 同一服务器的情况，不是本机新服务：

```dotenv
CR_S3_ENDPOINT=http://127.0.0.1:9000
CR_S3_ENDPOINT_INTERNAL=http://host.docker.internal:9000
CR_S3_ACCESS_KEY=<专用访问键>
CR_S3_SECRET_KEY=<专用密钥>
CR_S3_BUCKET=cr-s1-local-e41d9ed6cf
```

`CR_S3_ENDPOINT` 用于主机检查，`CR_S3_ENDPOINT_INTERNAL` 必须从容器内可达。Linux 使用 host-gateway 访问服务器已有服务；已有服务只绑定回环时须另配置可达的受限接入，不应为此开放公网端口。

历史诊断身份仅有桶查询及 `infrastructure-checks/*` 读写/删除权限，不代表业务发布权限；历史受限 STS 发布/回读验收已通过，但不等于持久 worker 身份已部署，见 [独立验收](validation/S3-EXISTING-MINIO-INTEGRITY-01-review.md)。应用不保存管理员凭据，不自动创建桶。默认 Compose 和开发脚本始终只核对现有桶，缺桶或缺凭据直接失败；`--external-storage` 保留为兼容参数，省略也不会启动 MinIO。以下为操作说明，本次未执行服务器命令：

```sh
python scripts/dev.py up --external-storage
python scripts/dev.py health --external-storage
python scripts/dev.py migrate --external-storage
python scripts/dev.py verify --external-storage
python scripts/dev.py down --external-storage
```

正常联网路径从镜像 digest 和依赖锁构建。当前服务器外部 DNS/拉取不可用，实测采用下面离线路径；不将在线路径说成服务器已测成功。

### 新开发机的存储要求

新开发机同样只能连接服务器现有 MinIO。仓库已移除独立 MinIO service、镜像候选和 `local-storage` profile，不提供本地替代服务。没有现有服务地址或受限凭据时，仍可安装源码和运行离线单元测试，但不能宣称存储集成已通过。不得为运行开发命令自动创建桶或改变服务器配置。

### 离线服务器

在联网机器（Python 3.13 且有 pip、uv、Node/npm）从同一个 checkout 准备：

```sh
python scripts/prepare_offline.py
```

它导出带哈希的锁定 requirements，下载 Linux/amd64 wheels，按 package-lock 下载 npm cache，产生忽略的 `.local/s1/offline/python`、`web` 和 `sha256.json`，不打包 .env、私人资料、S0 运行结果或主机虚拟环境。基础镜像需在联网 Docker 主机按 `infra/images.lock.json` 的 digest 拉取，用 `docker save` 导出并通过可信通道传输。Windows 本轮无 Docker，实际通过 registry manifest 选择 Linux/amd64、逐 blob 校验 digest 后生成归档；服务器 load 后再次核对 image config ID。不要用任意同名本地标签跳过核验。

将源码、上述两个 context 和基础镜像归档复制到授权项目目录。核验归档 SHA256 与 `sha256.json` 后，在该目录执行（镜像归档路径按实际文件替换）：

```sh
docker load -i .local/s1/images/python.tar
docker load -i .local/s1/images/node.tar
docker load -i .local/s1/images/redis.tar
docker load -i .local/s1/images/pgvector.tar
python3 scripts/verify_images.py
docker build --network none -t cr-s1-python:local .local/s1/offline/python
docker build --network none -t cr-s1-web:local \
  --build-arg NEXT_PUBLIC_API_ORIGIN --build-arg NEXT_PUBLIC_CR_AUTH_MODE .local/s1/offline/web
python3 scripts/dev.py init
# 按上一节在本地 .env 填入专用存储配置；不要覆盖已存在的 .env。
python3 scripts/dev.py up --offline --external-storage
python3 scripts/dev.py health --offline --external-storage
python3 scripts/dev.py migrate --offline --external-storage
python3 scripts/dev.py verify --offline --external-storage
python3 scripts/dev.py down --offline --external-storage
```

离线 Python build 用锁导出的 `--require-hashes` 安装传递依赖，再从同一个源码构建三个包；使用与在线构建相同的非 root 用户、入口和迁移。`uv sync --offline --find-links` 无法取代 cache 中缺失的锁定 wheel URL，因此离线 Dockerfile 使用哈希 requirements，这是实测后的处理。npm ci 使用离线 cache，仍校验 package-lock integrity。

## 启动拓扑及检查

`up` 编排 PostgreSQL、Redis、迁移任务、现有对象存储核对、API、Linux Celery worker、Web，等待健康后实际发送三种诊断任务并检查数据库结果和 S3 往返。第一次运行会写合成诊断记录；重复运行不会覆盖用户资料。`down` 只按当前 CR Compose 清单停止服务，不删数据、不清理 orphan 容器、不停止外部 MinIO。

| 端口 | 用途 | 绑定 |
| --- | --- | --- |
| 3000 / 8000 | Web / API | 127.0.0.1 |
| 55433 / 56379 | 专用 PostgreSQL / Redis | 127.0.0.1 |

专用 PostgreSQL/Redis 数据使用 checkout 内 `.local/volumes/{postgres,redis}` bind mount；MinIO 数据和既有 CR 桶由服务器现有服务管理，不新增存储挂载。Redis 使用随机密码与 AOF，避免接入已有系统 Redis。API/worker 以 UID 10001、Web 以 node 用户运行。

浏览器打开 [本地 Web](http://127.0.0.1:3000)，[API OpenAPI](http://127.0.0.1:8000/docs)。远端通过现有 SSH 登录方式建立隧道，例如：

```sh
ssh -N -p <SSH端口> -L 127.0.0.1:13000:127.0.0.1:3000 -L 127.0.0.1:18000:127.0.0.1:8000 <用户>@<服务器>
```

随后访问 `127.0.0.1:13000` / `127.0.0.1:18000`。不要把密码写在命令行或项目文件中。配置/状态排错不应输出 `docker compose config` 完整值或原始 `.env`。

源码开发时先启用基础设施，另开终端 `python scripts/dev.py api`、`python scripts/dev.py web`。若 Compose 的 API/Web 正在运行，应先只停止本项目对应容器以释放 8000/3000；不要同时绑定相同端口。Web 使用同源 `/api/health`，服务器调用 `CR_API_ORIGIN`（默认本机 API），不把内部配置或凭据发送浏览器。`npm run start` 从 standalone 输出启动，需先 build。

API `/health/live` 不依赖数据库；`/health/ready` 检查 PostgreSQL、vector extension、正式迁移版本，失败返回 503 + `DATABASE_NOT_READY` + request_id。统一管理命令的 health 另外检查 Redis、worker 控制响应和存储桶，verify 则实际投递正常/重试/失败任务并核对 PostgreSQL 记录。Redis 结果仅用于诊断，不取代数据库。

## 回归与边界

```sh
python scripts/dev.py test
# dedicated S1 infrastructure started and host .env configured:
# PowerShell: $env:CR_RUN_INTEGRATION='1'
# POSIX: export CR_RUN_INTEGRATION=1
uv run --locked python -m pytest tests/test_integration.py -q
```

未启用集成标志时该测试明确 skipped；单测入口排除 integration，不代表它已通过。实际容器验证以 `dev.py verify` 为独立入口，无 eager 模式、无付费模型。

S0 的 Checkpoint、UNKNOWN 工具边界、迁移整理为：

```sh
# 在进程环境注入 CR_REGRESSION_ADMIN_URL，目标必须是专用测试 PostgreSQL 管理连接。
python scripts/dev.py regression
```

CR_REGRESSION_ADMIN_URL 使用 psycopg 支持的 `postgresql://` URL 或 conninfo；不要带 SQLAlchemy 的 `+psycopg` 驱动后缀。

该入口将明确的 S0 源文件复制到 `.local/s1/s0-regression-<随机ID>`，创建独立随机测试库，运行 27 项 checkpoint/HTTP 工具异常测试及空库重复迁移探针；不更改 S0 历史证据、不下载 Embedding、不调用 LLM。原始 S0 默认使用其自身锁，根正式包不导入 s0_probe。测试库和证据保留供诊断，不自动 DROP 或清空。正式 migration 只 upgrade，数据破坏或降级不在统一入口内。

本批诊断任务的重试仅适用于合成检查，不代表研究任务恢复、worker 租约/fencing 或外部写操作幂等已完成。后续按四阶段计划推进：下一目标是公开资料研究闭环；OIDC/上传/CI/监控按多用户、私人输入、协作发布及运行需求分别承接。
