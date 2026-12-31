# ADR-0010：受控本地研究 API

日期：2026-10-21。状态：阶段 3 本地 opt-in 例外。

## 决策

在 ADR-0007“不接受未经鉴权业务 HTTP 接口”的原则下，增加范围极窄的受控本地例外：操作者显式设置 `CR_LOCAL_RESEARCH_API_ENABLED=true`，并在 API 进程配置一个有效的 `CR_RESEARCH_WORKSPACE_ID` 与 `CR_RESEARCH_ACTOR_ID`。这两个 UUID 是唯一服务端主体；HTTP 请求不得选择或覆盖身份。任何设置缺失/非法时，研究路由 fail closed，health 路由保持可用。默认关闭。

例外只适用于仓库支持的本机拓扑：`python scripts/dev.py api` 固定监听 `127.0.0.1`；Compose 的 Web/API 宿主端口固定发布到 `127.0.0.1`。研究路由还校验 loopback Host；写请求要求 `Origin: http://127.0.0.1:3000` 和 Fetch Metadata `Sec-Fetch-Site: same-site` 或 `same-origin`。仅对该精确 Web origin 配置非凭据式 CORS。不得加入宽泛 CORS、反向代理/隧道公网入口或额外 Host/Origin。

本例外不是 HTTP 身份认证或多用户授权。不得用于公网、团队/多用户、共享 API、反向代理暴露、非仓库本地启动方式或自定义端口发布。改变部署拓扑前，必须先采用经审查的应用鉴权方案并撤销此例外。RLS 与服务端固定 WorkspaceContext 是数据库隔离层，不替代 API 身份认证。

## 接口范围

- `POST /v1/research-plans`：使用合成个人事实、单份粘贴 JD、公开来源和预算创建待确认研究计划。
- `POST /v1/research-tasks`：客户端提供稳定 task UUID、goal 和当前 core 支持范围内的预算；重复 UUID 与相同 payload 返回原任务，不同 goal/budget 返回冲突。该幂等键不代表 exactly-once。
- `GET /v1/research-tasks/{task_id}`：读取任务状态。
- `GET /v1/research-tasks/{task_id}/plan`：读取当前计划、版本、摘要和决定状态。
- `POST /v1/research-tasks/{task_id}/plan`：只在待确认状态编辑计划，并以当前版本执行乐观并发校验。
- `POST /v1/research-tasks/{task_id}/plan/decision`：以当前版本和摘要显式确认或拒绝；确认后才创建执行 Outbox。
- `GET /v1/research-tasks/{task_id}/report`：读取最终报告。

计划路由沿用既有 loopback Host、Origin、Fetch Metadata 和固定服务端主体约束。profile-plan 任务的计划/任务/报告读取以及 core/CLI 的取消、暂停、继续和 worker claim 均执行 owner guard；legacy 公开研究任务保持原行为。这仍不是 HTTP 多用户认证。

路由只调用 core 任务/计划/报告 API；HTTP 不开放事件流、取消、暂停、继续、身份初始化或管理接口。
