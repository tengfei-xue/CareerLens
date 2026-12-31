# 阶段 2 有限收口验证

日期：2026-10-20。范围：来源发布封存、四阶段主路线、完整首次 Git 基线。本次不实现 OIDC、上传、Agent/RAG、报告或记忆，不升级依赖，不部署现有服务。

## 1. 复核与修复

开始时仍为 unborn master，无 HEAD；origin 是原有 GitHub CR-PersonalAgent 仓库，ls-remote 无引用。index 有 108 项，工作区另有未暂存/未跟踪内容。按本次明确授权审查完整工程作为首次基线，不只提交修复的孤立文件。本批开始的哈希、status、index 副本在忽略的 `.local/stage2-closure`，没有 reset/clean/restore/覆盖用户文件。

真实 0003 合成库 `cr_s1b2_test_d948f9344f72` 复现：ready 版本追加 chunk 成功；删除 chunk 后同 UUID 写不同正文成功；ready → indexing 成功；chunk UPDATE 返回 23514。额外确认设置 active 指针后，ready+active 也允许追加及同 UUID 删除重建。记录为 `reproduction.json`，不是 mock。补充脚本首次把 JSON 常量的冒号误识别成 SQLAlchemy 绑定参数，事务回滚；改用参数化 ORM INSERT 后真实复现通过。

新增迁移 `0004_source_publication`，没有改写 0001–0003：

- source_versions 增加 published_at 与状态/时间组合检查；数据库自动封存 ready，禁止伪造、清除时间或回退构建态，deleted 不可复活。
- 构建中可 INSERT/DELETE chunk；UPDATE chunk 仍拒绝。发布后 INSERT/UPDATE/DELETE 及删版本后重建均拒绝。新解析必须创建新版本。
- chunk 写入与发布锁同一父版本；READ COMMITTED / REPEATABLE READ 下两个锁顺序、INSERT/DELETE 均用两个真实 cr_app 连接竞争，并通过 pg_blocking_pids 确认实际阻塞，非仅 sleep 推测。
- active 只指向同来源已发布 ready 版本；取消激活后允许终态 tombstone。已封存数据的物理清理未开放，未来需受控维护方案；不把 tombstone 当作完成隐私删除。
- 原 RLS、事务 SET LOCAL/SAVEPOINT、复合外键、GIN 和版本乐观锁保留。函数 SECURITY INVOKER、固定 search_path，应用没有 owner/BYPASSRLS。详见 ADR-0008。

0004 回填既有 ready，时间为迁移时间；active 非 ready 的历史异常明确失败并回滚。历史已遭改写的内容无法由 seal 自动恢复，需用可信原文核对并建新版本。升级需要短维护窗口并同步匹配应用 readiness revision。

## 2. 实际运行结果

数据库全部使用本机 PostgreSQL 16.15 / pgvector 0.8.2 的新建合成测试库；未向 postgres 维护库/业务库建表，未改 PostgreSQL 程序、服务、配置、防火墙或既有 .env。cr_app 是真实非超级用户 LOGIN，测试不是超级用户 SET ROLE 伪装。

| 验证 | 本次结果 | 原始证据（本机忽略目录） |
| --- | --- | --- |
| 数据库/API/模型独立回归 | 73 passed，0 failed/errors/skipped；其中 DB 70 项 | stage2-closure/database.xml、database.log |
| 完整根测试，含真实队列/对象存储 | 74 passed，0 failed/errors/skipped，15.67 秒 | stage2-closure/native-all-tests.xml |
| 空库升级及重复 upgrade/bootstrap | 0001 → 0004 通过；含 0003 已有 ready/chunk 的回填；ORM metadata 无差异 | 上述测试及 runtime-result |
| 发布封存与竞争 | 构建写入、新版本、发布后追加/修改/删除重建/退回/时间篡改均覆盖；8 组竞争通过 | 数据库测试 |
| 隔离/约束/连接池 | 自己可读，跨空间读改删拒绝；缺身份默认拒绝；FK/唯一/检查、权限/乐观锁、4 种事务结束后连接复用通过 | 数据库测试 |
| Celery / Redis / MinIO | 真实 Linux prefork；success、retry_once、fail 的数据库状态/次数符合预期；专用桶前缀对象往返通过；非 eager | native-all-tests.xml、native-worker.log |
| API / Web 生产启动与连通 | live/ready/OpenAPI、Web 首页及同源 /api/health 均 200；schema=0004 | native-runtime-result.json、native-api.log、native-web.log |
| Compose | 当前配置经 docker compose config --quiet 通过；未重建/部署整栈 | native-runtime-result.json |
| S0 recovery + 工具异常 | 27 passed，0 failed/errors/skipped；独立迁移探针 exit0 | stage2-closure/recovery.log，.local/s1/s0-regression-* 最新 recovery.xml / regression.json |
| Ruff | check 通过，format --check 通过（26 文件） | 实际命令输出 |
| Web 生产构建 / 类型 | Next.js build 通过；tsc --noEmit 通过 | python scripts/dev.py build 输出 |

上述原始证据都在 `.local/`，不把运行配置/原始日志提交。公开验证文档保留汇总与可复现命令；历史 S0 合成证据保留在 spikes/s0/results。

本次 S0 原始目录为 `.local/s1/s0-regression-afcc46ad4349`。Git 全量空白检查报告历史 `spikes/s0/results/boundaries.xml` 中 21 行 traceback 尾随空格；为保留证据不改写它。排除该历史证据后的 `git diff --cached --check` 通过，源码/文档没有尾随空白。

## 3. 复现

使用既有锁文件安装，具体启动见 LOCAL_DEVELOPMENT。由操作者通过进程环境注入专用测试管理员及 cr_app 密码，不将密码放入命令示例或日志：

```sh
uv sync --locked
uv run --locked pytest tests/test_database.py tests/test_api.py tests/test_models.py -q
uv run --locked ruff check
uv run --locked ruff format --check
python scripts/dev.py build
# 需已运行 Redis、专用 worker（非 eager）与受限 S3；设置 CR_RUN_INTEGRATION=1：
uv run --locked pytest tests -q
# CR_REGRESSION_ADMIN_URL 用 postgresql://，不是 postgresql+psycopg://：
python scripts/dev.py regression
```

DB 测试要求 CR_DB_TEST_ADMIN_URL / CR_DB_TEST_APP_PASSWORD；完整根测试另需应用 DB/Redis/S3 环境。空缺导致的 skipped 不代表通过。本次全部显式配置后执行，无跳过。测试库为随机 cr_s1b2_test_* / cr_regression_*，保留便于排查，不自动 DROP。

本次复用已授权 Linux Docker/Redis/MinIO，通过回环 SSH 隧道连接本机新合成库；只使用已有镜像的临时 worker，在内存加载选定模块，宿主机源码上传数 0，无镜像拉取、服务重建或业务数据操作。成功验证后临时容器/隧道和本地 API/Web 都已停止。

## 4. 真实失败、限制与后续处理

第一轮新数据库测试有 11 失败：2 项旧测试仍断言 0003/把 indexing 赋给已是 indexing 的对象，9 项因本次文本读写遗漏显式 UTF-8 导致合成中文被误转码。已修复断言、用真实状态变化验证乐观锁、恢复合成文本，并重跑全部通过。没有吞异常或降低封存/RLS 校验。

首次临时 SSH 验证发生 WinError 10053，worker readiness 未取得结果，清理命令也因连接断开失败。重新连接只读确认没有该前缀临时容器存留；加入验证连接 keepalive 后重跑完整集成成功并清理。它是本次真实失败，不能用上一批通过代替。本次未修改产品网络/依赖。

未验证：当前整套 Compose 镜像重建启动、默认独立 MinIO profile 的完整集成、公网/TLS、备份恢复、负载、完整故障矩阵、真实模型业务链。原 PostgreSQL 服务监听所有网卡的既有设置未改，不宣称其已经满足生产隔离要求。本次没有付费模型调用。完整私有数据删除尚未实现。

## 5. 四阶段与 Git

README、IMPLEMENTATION_PLAN、NEXT_STAGE、文档索引统一四阶段：1 限定技术验证通过；2 工程/数据底座本次收口；3 公开资料研究闭环未实现，是下一产品目标；4 完整产品/上线未实现。旧 S0–S8 仅保留工作包映射与历史记录。OIDC、上传、CI、监控按实际触发依赖安排，没有删减最终需求。

首次基线按完整显式文件清单暂存；排除并保留本地 .idea 的 7 文件、flowgraph.png、两份原暂存 pytest.log，以及全部 .env/.local/依赖/缓存/私人资料。已检查候选内容中的实际已知凭据、连接密码/Token/私钥模式；命中仅为随机配置生成代码、安全示例与合成测试值。锁文件、旧迁移及 .env 与本任务开始哈希一致。

首次完整基线实际提交：`054eddf97a21e73142f7a263c5a30eef3641a588` — `feat: establish runnable baseline and seal source versions`，138 文件。`git push -u origin master` 成功，远程新增 master 并建立 origin/master 跟踪。没有强推、更换 remote、改写历史或新建额外分支。提交后工作区干净，10 个指定排除文件仍保留且受忽略规则保护；本节后续补记单独以 docs 提交推送，最终提交号可用 `git log` 查询。

下一项具体范围和验收见 NEXT_STAGE：真实公开输入到引用报告/Web；持久化任务的最小执行协调、来源版本/定位和隔离/错误/恢复测试同步完成。本次到此停止，不自动开发。
