# ADR-0011：合成个人资料和岗位研究计划

日期：2026-10-22。状态：阶段 3 本地受控研究计划闭环。

## 背景

阶段 3 需要可追溯的个人事实/单个岗位输入、可编辑研究计划，以及用户确认后再执行。系统已有 workspace RLS、任务 owner、run `input_snapshot`、不可变 `research_task_events`、waiting_user 状态和事务 Outbox；另建 plans/profile/jobs 表和 migration 会重复表达尚未支持完整生命周期的数据。

## 决策

- 使用严格 Pydantic 类型保存 1–12 条合成个人事实、一份用户粘贴 JD、1–3 个现有 allowlist 固定 commit Markdown 来源和有界预算。个人事实明确为自述或证据不足；缺失事实保持未知。引用片段必须包含原陈述，且不自动转为已核验能力。
- 创建时在 run `input_snapshot` 保存不可变原始请求及版本 1，任务/run 为 `waiting_user`，写一条计划事件，不建 Outbox。编辑只允许 pending 状态，版本递增、摘要绑定请求/版本/内容；任务事件保留每个版本。
- 确认要求当前版本及摘要完全匹配，在同一 PostgreSQL 事务中保存 confirmed 状态、事件和唯一执行 Outbox。拒绝保存 rejected/cancelled 终态且不派发。确认/拒绝使用显式 API；CLI、worker claim、取消和恢复不能绕过决定状态。计划详情、报告和取消/暂停/恢复对此类任务校验 task owner；legacy 公开研究任务保持原行为。
- worker 只从已确认版本读取来源、研究问题、差距问题和预算；岗位/个人输入以纯文本展示，绝不把原文当成工具指令。该范围复用现有来源采集、检索、持久化图和报告路径，不声称完整能力匹配或真实模型研究已经实现。
- 新任务路由沿用受控本地 API 的固定服务端主体和 Host/Origin/Fetch Metadata 检查。没有 OIDC/HTTP 多用户认证或私人简历授权；Web 明示仅供虚构资料本地验收。不得用于真实个人简历或公网多用户服务。

## 后果与验证

输入快照、预算和事件沿用已有 schema，因此不新增 migration。计划正文留存在受 RLS 保护的 task/run snapshot 和事件；诊断日志不得记录业务正文。摘要不含任务状态，使确认前后同一版本保持稳定。按 task UUID 可恢复当前计划及事件历史；已确认或已拒绝计划不可编辑，改变输入需要新 UUID。

真实 PostgreSQL 回归覆盖版本编辑/竞争、确认与 Outbox 原子性、拒绝、owner 隔离、无副作用、CLI/worker 门禁及模型缺失终态。Web 单元与合成浏览器冒烟覆盖版本冲突、确认、拒绝和响应校验；合成 API 不等价于真实服务联验。公网来源、MinIO 对象业务权限、真实模型、OIDC、上传与最终报告端到端仍待分别验收。
