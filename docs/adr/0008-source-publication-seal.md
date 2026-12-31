# ADR-0008：来源版本发布后永久封存

日期：2026-10-20。状态：采用。细化 ADR-0007 的不可变内容规则，不变更技术栈。

## 问题与边界

0003 下 chunk UPDATE 被拒绝，但 ready 版本仍能 INSERT/DELETE chunk，删除后可同 UUID 换正文；index_status 也能退回 indexing。已在独立合成库复现，见阶段 2 收口记录。未改写 0001–0003，通过新迁移 0004 修复。

构建状态 pending/indexing/failed 可追加、删除并重新插入 chunk；chunk UPDATE 继续一律拒绝。source_versions 的正文哈希、对象位置、解析/索引配置在创建后始终不可修改。构建完成后置 ready 即发布，不要求已经成为 active_version；直接 INSERT ready 也立即封存。

新增数据库管理的 published_at。调用者不能指定非空初值、清除或更改；ready 自动设置时间。已发布版本只能保持 ready 或变成终态 deleted，不能退回 pending/indexing/failed，deleted 不能复活。检查约束同步限制时间与状态组合。新的解析结果必须创建新版本（可通过新的解析/索引配置版本区分同一原文）。

## 并发与隔离

chunk INSERT/DELETE 的 invoker 触发器按 workspace+version 查询父版本并 FOR UPDATE，检查未封存、未删除后才写入。发布 UPDATE 自然取得同一行锁：先写入则发布等待其事务提交；先发布则写入等待后拒绝。锁持有到事务结束，提交 ready 后同事务追加也被拒绝。READ COMMITTED 下拒绝码 23514；REPEATABLE READ 的旧快照并发更新可返回 40001，调用者回滚并重新读取，不得跳过检查。

active_version 只能指向同来源/空间的已发布 ready 版本，校验也锁定该版本。0004 的 tombstone 检查仅用普通 SELECT，已复现 REPEATABLE READ 旧快照漏过新激活；因此原先关于激活/删除竞争安全的判断不成立。由 [ADR-0009](0009-source-activation-tombstone.md) 和新迁移 0005 补充：先锁所属 source 行，再检查 active 指针；冲突显式回滚。所有新增函数为 SECURITY INVOKER，固定 search_path，撤销 PUBLIC 执行权限；原 FORCE RLS、复合外键和 GIN 索引不变。事务身份仍沿用 tenancy.py 的外层事务+SET LOCAL+SAVEPOINT。

## 删除与迁移

已发布版本及其 chunk 默认禁止物理 DELETE（包括普通管理员 DML），阻止删除重建。当前合理删除路径仅为取消激活后设置 deleted，并保留封存内容；业务读取/检索未来必须过滤终态。本次不提供 HTTP 删除或物理清理后门。完整隐私删除由未来受控维护角色/任务、引用/对象/checkpoint/备份清理及审计协同设计，经新决策和迁移开放；不能使用客户端可 SET 的 GUC 作为清理权限。没有承诺当前 tombstone 已实现私人资料删除。

0004 在短维护事务内锁三表，回填所有既有 ready 的 published_at（迁移时间，不假称原发布时间）。既有 active 指向非 ready 时明确失败并完整回滚，须在维护窗口审查既有数据后处理，不静默改状态。旧 deleted 且无发布历史的记录仍为终态，不能再添加 chunk 或复活。0004 不能追溯修复历史上已经替换的内容，应按可信原文核对重建新版本。

本 ADR 发布时应用 readiness 要求 0004，现由 ADR-0009 更新为 0005；先维护迁移再启动对应应用，不宣称混用旧版本可零停机。downgrade 禁止自动解除封存。ORM 与真实迁移 metadata 无差异。测试包含旧 ready 回填、两种隔离级别/两个锁顺序的 INSERT/DELETE 竞争、状态/时间戳绕过、受限角色、跨空间/连接池及既有版本回归。
