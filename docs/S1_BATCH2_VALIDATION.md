# S1 第二批：正式模型与工作空间隔离验证

> 历史批次记录：当前进度、Git 结果和下一步以 [阶段 2 收口](STAGE2_CLOSURE_VALIDATION.md) 与 [四阶段计划](IMPLEMENTATION_PLAN.md) 为准。本文原始测试与当时限制保留。

日期：2026-10-20。范围按 NEXT_STAGE 第 4 项；没有实现 OIDC、上传、Agent、RAG、报告、长期记忆或公网部署。新增依赖为 0，uv.lock/package-lock.json 保持批次开始时的内容。

当前状态：模型/RLS/约束已在独立 PostgreSQL 16.14，以及用户本机现有 PostgreSQL 16.15/5432 + pgvector 0.8.2、非超级用户 cr_app 下实际通过。用户提供压缩包后已补装兼容扩展；原先缺少 vector 的迁移失败保留为历史记录，后续原生实例结果单独记录如下。

## 文件与实现

| 文件 | 实际变化 |
| --- | --- |
| packages/core/src/cr_core/models.py | 六张正式表、诊断表 metadata、类型、外键/唯一/检查/索引、ORM 版本锁 |
| migrations/versions/0002_workspace_sources.py | 新表、约束、GIN、版本/时间触发器、来源内容不可变触发器；0001 未改 |
| migrations/versions/0003_workspace_rls.py | 六表 ENABLE/FORCE RLS、USING/WITH CHECK、角色前提检查、最小授权、事务身份 SQL 函数 |
| packages/core/src/cr_core/tenancy.py | WorkspaceContext、受限角色检查、成员检查、SET LOCAL 与外部事务绑定的 Session |
| packages/core/src/cr_core/database.py / config.py | 独立迁移连接、精确 revision 与角色健康检查、UTC 连接选项；迁移不回退使用应用连接 |
| migrations/env.py | 正式 ORM metadata、类型比较，保留外部 connection 注入用于真实迁移测试 |
| scripts/bootstrap_database.py | 专用库预检查、创建/验证 cr_app、不重置旧角色密码、重复升级；拒绝系统维护库及缺少 vector 的环境 |
| apps/worker/src/cr_worker/tasks.py | 原诊断事务新增受限角色断言；原成功/重试/失败逻辑保留 |
| infra/compose.yaml / .env.example / scripts/dev.py | 管理/应用随机凭据分开；仅 migrate 接收管理连接；database-test 入口；已有 .env 保留 |
| tests/test_database.py / test_models.py | 真实空库/迁移/漂移/权限/RLS/约束/版本/池回归，以及模型 DDL 编译测试 |
| docs/LOCAL_DEVELOPMENT.md、ADR-0007、S1_VALIDATION.md、NEXT_STAGE.md、docs/README.md | 复现说明、信任边界、兼容性、实际验证入口；第一批历史结果保留 |

正式表：users（issuer+subject 唯一）、workspaces、memberships（空间+用户唯一）、sources（空间+URI 唯一）、source_versions（空间+来源+内容哈希+解析/索引配置唯一）、chunks（空间+版本+ordinal 唯一）。全部 UUID 主键、带时区创建时间；可变状态表另带 version/updated_at。来源和 chunk 的空间关联使用复合 FK；active_version 同时绑定自己的来源身份。检查约束覆盖非空标识、状态/角色/访问范围、正版本号、SHA256 格式、非负 ordinal、非空 JSON 对象定位等。关键词使用分词文本生成 simple tsvector + GIN；没有实现分词、索引或检索业务。

## 上下文与角色

应用固定 cr_app，非超级用户、无 BYPASSRLS/CREATEDB/CREATEROLE/REPLICATION、无角色继承、无库/schema/表所有权。身份三表只读；来源三表 CRUD 受 RLS；诊断表仅 SELECT/INSERT/UPDATE；DDL/TRUNCATE/TEMP/身份写入拒绝。角色初始化需要受控管理员，不是客户端接口。

workspace_session 接收服务端已验证的 actor/workspace UUID，外层连接事务设置参数化 set_config(..., true)，检查有效成员，再建立绑定 Session。内部 commit/rollback 只操作 SAVEPOINT，退出时外层统一结束事务。单连接池以相同 pg_backend_pid 验证提交、异常、约束失败和 SAVEPOINT 回滚后身份均为空。没有自动从 HTTP header 或模型输出相信用户身份。

六表均 FORCE RLS。来源策略的 USING 和 WITH CHECK 同时检查当前空间与有效成员；用户/空间/成员关系有最小只读策略。应用账号可 SET 自定义 GUC，因此仍信任应用进程；OIDC、应用授权、对象权限和检索过滤不能省略。完整设计及限制见 ADR-0007。

## 实际验证与证据

本机独立测试 PostgreSQL 使用项目中第一批已有运行时，不是此次新安装系统服务；只创建随机 cr_s1b2_test_/runtime_ 测试库，所有资料为合成数据。未 DROP 数据库、修改用户业务库或覆盖历史 S0 文件。

本批验证结束时已停止本批启动的独立 55433 实例，合成测试库和证据保留；用户安装的 5432 系统服务未停止。临时 API/Web、一次性 worker 及本次新建隧道均已停止，服务器原有服务未改动。

| 项目 | 实际结果 |
| --- | --- |
| 完整根测试 | 最终同次运行 55 passed、0 failed、0 errors、0 skipped（51 数据库、3 API/模型、1 真实基础设施）；空库先升 0002 并重复、bootstrap/0003 重复、compare_metadata 无差异 |
| RLS | 真实 cr_app LOGIN/session_user，六表 ENABLE/FORCE；自己读写可行、跨空间读/更新/删除零行、越空间插入/迁移归属拒绝、缺失/部分身份均默认拒绝 |
| 权限和约束 | 非成员/已撤销成员/停用主体/停用空间拒绝；跨空间 FK、同空间错误 active_source FK、重复键、状态/哈希/ordinal/locator 检查拒绝；DDL/TRUNCATE/TEMP/SET ROLE/身份写入拒绝 |
| 版本/时间/池 | ORM 来源及索引状态 stale write 拒绝；UTC 时间、触发器递增版本；同一物理连接四类事务结束后上下文为空 |
| 实际队列/存储 | 独立队列、真实 Linux prefork Celery，cr_app 连接新库；成功1次/重试2次/终态失败1次的数据库与 Celery 结果一致；原 MinIO 私有测试桶 PUT/GET/DELETE 通过；eager=false |
| API/Web | 实际 Uvicorn /health/live、/health/ready、/openapi.json=200；Next standalone / 与 /api/health=200。临时进程验证后停止 |
| 前端构建/类型 | npm run build、npm run typecheck 通过（Next 16.4.2 / TypeScript 5.9.3）；未添加 Python 类型检查器，项目已有 Python 门禁为 Ruff |
| Python 包 | uv build --package cr-core 生成 sdist/wheel 成功；产物仅在忽略的 .local |
| S0 | 27 passed、0 failed/errors/skipped；重复迁移探针 exit0；旧源码与证据 SHA256 保持 |
| Compose | Docker Compose 2.28.1 对更新后配置校验 exit0；本批未部署/重建整套 Compose，不将配置校验说成全栈新容器启动通过 |
| Git/隐私 | 批次开始的 index 字节保持；原 S0/锁文件未改；配置与证据在 .local，不提交秘密 |

证据保存在本机忽略目录：`.local/s1-batch2/database.xml`、`database.log`、`all-tests.xml`（最终完整根测试）、`runtime-result.json`、`worker.log`（已脱敏）、`api.log`、`web.log`；S0 为 `.local/s1/s0-regression-62388a7c741f/recovery.xml` 和 `regression.json`。这些是真实输出但不加入 Git；公开文档仅记录汇总。

复现命令：

```sh
uv run --locked ruff check
uv run --locked ruff format --check
python scripts/dev.py test
# Inject dedicated test administrator and cr_app password via process environment.
python scripts/dev.py database-test
# Existing queue/storage started, application settings injected, eager disabled:
# CR_RUN_INTEGRATION=1
uv run --locked pytest tests/test_integration.py -q
python scripts/dev.py regression
```

S0 回归另需 CR_REGRESSION_ADMIN_URL。全根测试需要同时设置上述数据库变量和 CR_RUN_INTEGRATION=1；没有这些前提的集成测试会明确跳过，不代表通过。

### 服务器使用边界

本批没有上传源文件到服务器宿主机，没有新部署 API/Web/PostgreSQL/Redis/MinIO。临时 worker 使用已有 cr-s1-python 镜像，最终本地 Python 模块经 SSH stdin 在容器内存加载，专用队列隔离；通过只绑定回环的临时 SSH 反向隧道连接本机新测试库，并查询 pg_stat_activity 确认为 cr_app。worker 和本次隧道在验证后停止/移除；既有服务器服务和 MinIO 保持。本批没有为它安装工具链、拉取镜像或改系统配置。

### 真实失败和后续处理

1. 新增 UTC 验证首先发现会话返回 Asia/Shanghai（+08），尽管 timestamptz 内部按 UTC 存储。已在统一 engine 的连接 options 显式 timezone=UTC，测试使用正式 engine 工厂重跑通过。
2. 一次性 SSH 验证脚本在正式 venv 缺少 paramiko，首次启动失败；使用本机已有 SSH 库完成验证，不新增生产依赖。
3. 用户新安装 PostgreSQL 16.15/5432 最初缺 vector：真实空库 upgrade 在 0001 的 CREATE EXTENSION 失败（1 setup error，exit1）；迁移事务回滚，没有正式表。已有 0.8.2 conda 二进制元数据要求 libpq >=16.14,<16.15，未强行复制到 16.15。后续改用用户提供的 PG16 Windows x64 预编译包，安装后真实测试通过，见下节；原始失败证据保留为 before-pgvector-installed-database.xml/log。新 bootstrap 会在建角色前检查扩展存在。
4. 新安装服务当前 listen_addresses='*'（5432 监听所有网卡）；本批只用回环连接，未更改该用户系统服务的配置/防火墙，不能宣称它已达到仅本地监听要求。

## Git 与剩余事项

开始时 master 尚无 HEAD，origin 为原有 GitHub 地址，ls-remote 未返回分支。136 个已有文件含 108 个暂存项及大量未暂存/未跟踪内容；基线保存于 .local/s1-batch2/baseline.json、status-before、index-before。模型/迁移为本批新文件；启动配置、core 配置/数据库入口、worker 诊断和文档是基于原内容的定点修改，保留此前修改。其余既有暂存/未暂存/未跟踪文件归属不由本批认领。

未执行 git add/commit/push/reset/clean/restore。Commit hash/message：无。Push 分支/结果：未执行。原因：unborn master 的首个提交若包含现有工程将夹带用户既有内容；仅提交本批新增文件又会形成缺少基础工程的不可运行初始提交。按用户要求暂停提交/推送，继续安全实现与验证；没有擅自建分支或改历史。原 index 保持字节一致，详细原始路径清单见本机 status-before。

剩余：更新 Compose 的整套镜像/启动链尚未重新实跑；OIDC 到主体映射、CSRF/会话与应用鉴权、私有上传、业务删除及 CI 按后续批次实现。JSON 定位保存不等于解析器/引用语义验收，RLS 不等于完整认证。下一批建议先接 OIDC 与主体/工作空间映射，验证 HTTP 越权，再接私有上传；本批不自动继续。

## 本机 PostgreSQL 16.15 扩展补装与复验

用户提供 `D:\soft\pgvector\pgvector_pgsql_windows-0.8.6_16.zip`，下载来源的 Windows Zone.Identifier 指向 [andreiramani/pgvector_pgsql_windows 的 0.8.6_16 标签](https://github.com/andreiramani/pgvector_pgsql_windows/tree/0.8.6_16)。这是明确标记 Unofficial 的 Windows 二进制编译仓库；本批没有从官方源码复现构建，不将第三方包说成官方发布的 Windows 安装器。

外层是多版本合集，选择 `zip/0.8.2/vector.v0.8.2-pg16.zip` 保持已验证扩展版本。内层 README 标明 PostgreSQL 16 / Windows x64，vector.control 默认版本 0.8.2；PE machine=0x8664，DLL 依赖 postgres.exe/KERNEL32.dll，所需 177 个 PostgreSQL 符号在用户的 16.15 postgres.exe 中均存在。静态检查之后还通过真实加载与向量算子验证，不仅靠文件名判兼容。

| 文件 | SHA256 |
| --- | --- |
| 用户提供的外层 ZIP | b396799f9f4bab01c5b3b8c9e67fdd8193ea9b3c69bca0c51987c6a7e048198f |
| 选用的内层 0.8.2/PG16 ZIP | 5f9e5ba6ad5aa8dd35378c01c5107f930b148ba339cf8768a2241425cb09e4fa |
| 安装的 vector.dll | 3bebc1c9ee9eb5c6b8a25facd478d71b3b991976ab6b7501b136cefa3a3dbcbe |

普通进程第一次复制因安装目录 ACL 返回 PermissionError，未写入文件。随后使用固定哈希、路径白名单、冲突拒绝及 CreateNew 的 PowerShell 脚本，通过 Windows 管理员授权添加 39 个运行文件到 `D:\soft\PostgreSQL\exefiles\lib` 和 `share\extension`；已有文件覆盖数为 0，全部安装后哈希再次验证一致。脚本及清单保存在忽略的 `.local/s1-batch2/install-native-pgvector.ps1`、`native-pgvector-install.json` 和 `native-pgvector-install-result.json`。未修改系统配置、安装工具链或重启服务。

原生实例中使用新建合成测试数据库完成 0001 → 0002 → 0003 和重复迁移；实际 pg_extension 为 vector/0.8.2，向量 L2 距离 `'[1,2,3]' <-> '[1,2,4]'` 返回 1.0，cr_app 的 rolsuper/rolbypassrls 均为 false。独立运行数据库/API/模型测试 54 passed、0 failed/errors/skipped，证据为 installed-database.xml/log。新增实例没有 cr_local 管理角色，因此将测试中的固定 SET ROLE cr_local 修正为尝试切换到本次迁移管理员；仍必须断言 42501，未降低权限校验标准。

原生 5432 实例的最终同次完整根测试为 **55 passed、0 failed/errors/skipped**（`.local/s1-batch2/native-all-tests.xml`）。一次性 Linux prefork worker 通过回环反向 SSH 隧道连接该实例的新测试库，登录角色 cr_app；三种诊断任务、现有 MinIO 对象往返、API live/ready/OpenAPI 和 Web 首页/同源健康接口全部通过，结果在 `native-runtime-result.json`。API/Web/worker 和该次隧道均已停止，未向服务器宿主机上传源码。

S0 使用原生实例重新验证 **27 passed、0 failed/errors/skipped**，独立重复迁移探针 exit0，证据为 `.local/s1/s0-regression-2119c88d5460/recovery.xml`、`regression.json` 及 `.local/s1-batch2/native-recovery.log`。第一次传入 SQLAlchemy 专用 `postgresql+psycopg://` 时 psycopg 参数解析失败，改用其支持的 `postgresql://` 后通过；已补充到开发说明。未更改或跳过 S0 测试。

扩展文件安装到现有 PostgreSQL 程序目录，但 CREATE EXTENSION 只在新建的合成验证数据库内由迁移执行。根 .env 保持原内容；正式开发库切换与启用按 LOCAL_DEVELOPMENT 的角色/迁移步骤操作。用户 5432 服务保持运行，监听所有网卡的既有配置仍列为已知风险；本批没有修改配置或防火墙。Commit/Push 的原阻塞未变，暂存区保持原字节。
