# ADR-0007：S1 工作空间、来源模型与事务级 RLS

日期：2026-10-20。状态：S1 第二批采用；不包含登录、上传或资料解析。

后续细化：来源发布后封存、终态与并发规则以 [ADR-0008](0008-source-publication-seal.md) 为准；本文中的 0003 是当时的迁移版本。当前唯一主路线为 [四阶段计划](../IMPLEMENTATION_PLAN.md)，S0–S8 只保留为历史工作包。

## 模型范围与正式文档的关系

按 NEXT_STAGE 第 4 项落地 users、workspaces、memberships、sources、source_versions、chunks；保留第一批 infrastructure_checks。DATA_MODEL 的其他实体仍按 S2–S6 实施，没有删除最终需求。UUID 主键、UTC timestamptz、空间归属、复合外键、来源内容版本和 simple/GIN 定位索引沿用正式决策。

逻辑模型未冻结全部枚举/DDL，本批将状态和非空规则具体化在 0002 迁移与 ORM；来源种类为 jd/personal_file/web/paper/repository，索引状态为 pending/indexing/ready/failed/deleted。index_config_version 对应 DATA_MODEL 版本去重规则中的索引配置版本。canonical_uri 允许 NULL（尚无规范 URI 的私有资料），非 NULL 时空间内唯一；不做跨空间去重。来源 active_version 通过 workspace+source+version 三列外键绑定自己的版本，不能指向同空间另一来源。

source_versions 仅允许更新 index_status；内容及其解析/索引配置不可改写。chunks 不可原地 UPDATE；纠正时建立新来源版本。删除受外键约束，不通过 CASCADE 自动删除引用链；未来 tombstone/对象删除另批实现。locator_json 当前仅强制非空 JSON 对象；ADR-0003 的完整哈希/字符/字节/行号语义核验仍由后续解析与引用模块实现，不能把保存 JSON 说成解析器验证通过。没有实现检索、Embedding 或 active_version 切换业务。

users、workspaces、memberships、sources 和 source_versions 的状态使用 SQLAlchemy version_id_col 乐观锁；数据库 BEFORE UPDATE 触发器统一递增 version 并更新 updated_at。source_versions 的 version/updated_at 是可变索引状态的元数据，不改变内容快照。原生 SQL 调用者仍须在 WHERE 中校验预期 version，不能仅靠递增触发器实现乐观锁。

## 数据库角色与权限

CR_MIGRATION_DATABASE_URL 必须显式设置，与 CR_DATABASE_URL 指向同一专用数据库端点。bootstrap_database.py 创建 cr_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS；现有角色须验证权限和密码，不重置密码、不接管异常角色、不授予其他角色成员资格。cr_app 不得拥有当前数据库、public schema 或应用表。迁移需要管理员的建角色/扩展/授权权限；不自动改服务器全局配置。

public schema 取消 PUBLIC 的权限，应用只得 USAGE。专用数据库取消 PUBLIC 的 CREATE/TEMPORARY。应用只读 users/workspaces/memberships/alembic_version；对来源三表有受 RLS 保护的 CRUD；对纯合成 infrastructure_checks 有 SELECT/INSERT/UPDATE。不给 DDL、TRUNCATE、身份与成员关系写权限。身份初始化/成员分配保留给受控管理流程，OIDC 批次再设计服务端接口，浏览器或 worker 不持有管理连接。

角色属于 PostgreSQL 集群。固定 cr_app 名称只用于明确授权的 CR 环境；如同名角色已被其他工程占用，停止初始化并人工处理，不修改其密码或权限。迁移不自动创建全局角色，先 bootstrap，再 upgrade head。

## RLS 与上下文

六张正式业务表全部 ENABLE + FORCE ROW LEVEL SECURITY。users 只读当前有效主体，且须有当前空间有效成员记录；memberships 只读该主体当前空间的有效关系；workspaces 只读当前空间，主体/成员/空间必须均有效。sources/source_versions/chunks 的 USING 与 WITH CHECK 同时要求 workspace_id 匹配且空间可见。缺失/空上下文返回零行、写入拒绝；非法 UUID 直接报错。复合外键继续阻止跨空间关联，RLS 不替代约束。

WorkspaceContext 包含已验证的 actor_id/workspace_id UUID。API 与 worker 共用 workspace_session(engine, identity)：外部连接事务 → 验证 cr_app → 参数化 set_config(..., true)（SET LOCAL）→ 检查有效成员 → 绑定 ORM Session。Session 的内部 commit/rollback 只操作 SAVEPOINT；外部事务统一提交/回滚和归还连接。成功、异常、约束失败和内部 SAVEPOINT 回滚均测试同一 backend PID 复用后两个上下文为 NULL。业务不得缓存 Session 跨请求/跨任务，也不在事务里调用网络。

本批不接受 HTTP workspace header、不添加未经鉴权的业务接口。受控本地阶段 3 例外的明确范围见 [ADR-0010](0010-controlled-local-research-api.md)；它不是多用户/公网身份认证方案。未来 OIDC 必须验证 issuer/subject 并在服务端解析 actor；Celery 只接收服务端确认的上下文，再检查数据库成员关系。RLS 信任应用进程设置身份；持有应用数据库凭据或任意 SQL 执行能力的人可以自行 SET 上下文，所以 RLS 不是抵御应用账号被攻破的身份认证边界。应用鉴权、对象权限及检索过滤仍然必要。

## 迁移与兼容

0001 保持不变，0002 添加模型/约束/触发器，0003 加 RLS 和授权。Alembic env 使用 ORM metadata，真实库 compare_metadata 无差异。破坏性 downgrade 明确报错，遵循 IMPLEMENTATION_PLAN 的优先回滚应用/审查恢复计划；不自动删除角色、数据库或扩展。

API readiness 验证受限角色、vector 扩展和 0003 revision；旧管理员配置将失败。worker 诊断写入前也验证角色。第一批数据库升级后须同步升级应用；旧应用固定检查 0001，不宣称零停机兼容。本批未升级服务器原有 CR 数据库或重启其服务，只用独立本机测试库和一次性 Linux worker 验证。

Compose 将应用和迁移凭据分开传递，移除共享 env_file；API/worker/storage-init 不接收数据库管理员密码。已有 .env 不被初始化器覆盖，须手动按 LOCAL_DEVELOPMENT 更新。实测结果与限制见 S1_BATCH2_VALIDATION。
