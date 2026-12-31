# ADR-0012：既有 MinIO 上的来源对象摘要绑定

日期：2026-10-22。状态：采用；schema 与发布/回读已实现并通过本地限定测试，真实 MinIO 业务门禁未验收。

## 决定与边界

用户已明确选择“接受摘要绑定方案，继续实现和验证”。严格复用现有服务器 MinIO 及 CR 专用桶 `cr-s1-local-e41d9ed6cf`，不升级、不重建、不换后端、不新增桶。真实 FS/501 结果见 [能力记录](../validation/S3-EXISTING-MINIO-VERSION-01.md)。

采用应用每次新 UUID 键、可信本地摘要、数据库封存 manifest SHA256、manifest 绑定两个 blob 的摘要和大小、读取失配即拒绝的契约。新格式使用普通 PUT，禁止 SDK 自动重放写入；不使用 HEAD-then-PUT，也不将 UUID 当作原子保护。对象缺失、损坏或替换不得回退最新来源、其他对象或旧格式。

保证依赖应用/数据库可信及 SHA256 抗碰撞。它不阻止存储侧覆盖或删除，不能恢复已丢失原文，不等价于存储原子拒绝覆盖、WORM 或备份恢复。产品留存快照和备份恢复需求继续保留；真实 MinIO 业务身份与端到端链另行验收。

## 数据库与兼容

新增迁移 `0011_source_integrity`，为 source_versions 增加 storage_format 和 manifest_sha256。历史行只获得 `legacy-v1` 格式标识、摘要 NULL，不修改既有内容或伪造历史摘要。`sha256-v1` 必须具有 64 位小写十六进制摘要；其他格式或不合法组合由 CHECK 拒绝。

现有封存触发器比较整行 JSON，新增列同样创建后不可修改。ADR-0008/0009 的封存、RLS、锁顺序与 tombstone 语义保持。readiness 精确要求新迁移；维护迁移后启动匹配应用，不承诺混用旧应用。

发布/读取现已显式传递数据库摘要引用、保留历史指纹计算和旧格式读取。新配置指纹包含 storage_format，但保留关键词/混合索引前缀；不改写旧报告的 source_version_id。

写入客户端构造时 total_max_attempts=1，并在每个 PUT 的 before-send 拦截当前调用线程的第二次发送；拦截仅作用于当前客户端，finally 移除。独立 loopback HTTP 对照确证区域重定向可绕过普通预算，因此不能仅凭配置字典宣称无重放。失配及未知写入保留候选、明确失败，不进行 fallback 或清理。
