# ADR-0009：激活与 tombstone 的旧快照一致性

日期：2026-10-20。状态：采用。仅修正阶段 2 来源激活不变量，补充 ADR-0008；未进入阶段 3 业务。

## 根因与独立复现

0004 在 tombstone 时用普通 SELECT 查 active_version_id；即使锁了 source_versions 行，也不能刷新 REPEATABLE READ 的 sources 快照。真实 cr_app 双连接复现：A 建立 inactive 快照，B 激活并提交，A 将版本改为 deleted 并提交，新事务读到 active 指向 deleted。记录在本机忽略的 `.local/source-activation-fix/reproduction.json`，合成库 `cr_s1b2_test_0d6b61ea9d38`；没有操作业务库。

## 最小修复与隔离级别

新迁移 0005 增加 SECURITY INVOKER 的 cr_guard_source_tombstone 和触发器，不改写 0001–0004。对 deleted 的 INSERT / index_status UPDATE，按 NEW.workspace_id+NEW.source_id **始终** SELECT 所属 sources 行 FOR UPDATE，然后比较 active_version_id。不能只锁 WHERE active_version_id=NEW.id 的行，否则旧快照的零匹配仍会漏检。

READ COMMITTED 下锁等待结束后检查最新 source 指针，激活版本拒绝 tombstone（23514）。REPEATABLE READ 下 source 自快照建立后被激活更新，行锁读取触发 40001，整个工作空间事务回滚。反方向由已有激活触发器锁 source_version 并验证 published_at/ready，同样拒绝已删除版本或报序列化失败。实测支持 READ COMMITTED、REPEATABLE READ；没有将未测隔离级别列为验收范围。

同 source/workspace 复合外键、ready+published_at 激活检查、内容封存和八组发布/写入竞争机制保留。没有新增 ORM 列/表/索引或修改身份传递；models.py 仅补充触发器约定，metadata 与数据库仍无差异。未新增协调服务、重试框架或依赖。

## 锁顺序与错误传播

直接 UPDATE sources 激活先取得 source 行，再锁 version；直接 UPDATE source_versions tombstone 已取得 version 行，触发器再锁 source，存在反向锁序。数据库会检测循环并以 40P01 中止一个事务，这是允许且明确的竞争结果，不能当作提交成功。

未来业务事务如需稳定锁序，应先显式锁所属 source，再更新其版本/指针；多来源按固定 UUID 顺序取锁。当前基础层 workspace_session 不捕获 40001/40P01，不在失败的事务内继续执行，不自动或无限重试。调用者必须让完整外层事务回滚，再决定是否重新读取并有限重试；本次没有引入业务重试策略。

测试人为建立 source→version / version→source 循环，通过准确的参与者 PID 和 pg_blocking_pids 确认阻塞，再继续形成死锁；两种隔离级别都断言恰好一个 40P01、一个提交。测试只在外层事务已经退出后记录 SQLSTATE；未吞掉产品异常，也未以回滚假冒成功。所有竞争完成后用独立新事务验证最终 active 指针、状态、发布时间与归属。

## 迁移与兼容性

0005 短事务锁 sources/source_versions，检查既有 active 指针是否仍为 published ready；发现历史损坏则失败回滚，不擅自清空指针或恢复 deleted 版本。应在维护窗口从可信记录审查后处理，再重跑迁移。实测上述复现库首次 upgrade 返回 P0001，revision 保持 0004，新函数未遗留；仅对该合成库显式取消错误激活后，upgrade head 两次成功、metadata 无差异。

readiness 精确要求 `0005_source_activation`。停止本地应用写入，使用已有 bootstrap / alembic upgrade head / alembic check，再启动匹配的新应用；不宣称旧应用与新 schema 可混用。downgrade 拒绝自动移除安全性。正常先取消激活再 tombstone 在两种隔离级别均可提交。物理删除系统和自动历史数据修复仍未实现。

## 本次验证与范围

PostgreSQL 16.15 / pgvector 0.8.2，应用参与者均为真实 cr_app LOGIN（非 owner/超级用户）；管理员仅建专用合成库、迁移和观察锁。

| 检查 | 实际结果 |
| --- | --- |
| 独立复现 0004 旧快照漏洞 | 成功复现并由新事务确认损坏 |
| REPEATABLE READ 旧快照回归 | 40001；A 回滚，B 的 active+ready 保留 |
| 激活/tombstone 两个顺序 × 两种隔离级别 | 4 项通过，有真实阻塞证据；RC 拒绝 23514，RR 拒绝 40001 |
| 取消激活后 tombstone | 2 项通过 |
| 反向取锁的真实死锁 | 2 项通过，40P01 明确传播并回滚，另一方提交 |
| 数据库/API/模型全部回归 | 82 passed，0 failed/errors/skipped（13.65 秒），包含原八组封存竞争、RLS、复合约束、乐观锁和连接池清理 |
| 迁移/重复迁移/metadata/readiness | 通过；历史损坏的失败回滚也已实际验证 |
| Ruff check / format --check | 通过 |

证据：`.local/source-activation-fix/tests.xml`、`tests.log`、`upgrade.json`。复现前通过进程环境提供既有 `CR_DB_TEST_ADMIN_URL` 与 `CR_DB_TEST_APP_PASSWORD`，不将密码写入命令或日志：

```sh
uv run --locked pytest tests/test_database.py tests/test_api.py tests/test_models.py -q
uv run --locked ruff check
uv run --locked ruff format --check
```

没有更改前端、worker 任务或运行拓扑，因此本次没有重跑 Web 构建、远程队列、Compose 部署或 S0 recovery；其上次结果见阶段 2 收口记录，不冒充本次运行。未更改已有 .env、系统 PostgreSQL、服务、防火墙或用户业务数据。用户已有 AGENTS.md 修改保留且不纳入本次提交。

四阶段进度：1 关键技术验证限定通过；2 建立工程骨架，本次完成来源并发一致性修复；3 打通端到端研究任务仍是下一产品目标、未开工；4 完善可靠性与完整产品能力尚未完成。本任务 Commit/Push 后停止。
