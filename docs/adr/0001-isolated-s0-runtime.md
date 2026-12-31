# ADR-0001：隔离 S0 运行环境与依赖

日期：2026-10-19。状态：S0 已采用，生产环境待验证。

## 背景与决策

初始目录只有 docs，没有 `.git`、应用代码、依赖锁、数据库或模型配置。主机是 Windows 11，Python 3.13.2、uv 0.11.14、Node 24.21.0 可用；没有 Docker CLI 或已安装的 WSL Linux 环境。

验证代码放在 `spikes/s0`，不建立完整应用目录。Python 使用现有 3.13.2，项目要求 `==3.13.*`；直接依赖精确固定，传递依赖及哈希由 `uv.lock` 固定。实测 LangGraph 1.2.16、checkpoint 4.3.0、checkpoint-postgres 3.2.0、psycopg 3.3.6、Pydantic 2.14.1、FastAPI 0.146.0；详见 run.json。

数据库用 conda-forge 的 Windows PostgreSQL 16.14 + pgvector 0.8.2，经固定版本 micromamba 2.8.1 下载到项目 `.local`。micromamba 下载包固定 SHA256，所有数据库二进制包 URL/build/SHA256 固定在 `postgres-win-64.lock`，已实际从该 explicit lock 重建。仅监听 127.0.0.1:55432，SCRAM 随机密码，不注册系统服务、不修改全局 PATH。fsync 与 synchronous_commit 均开启。账号为 S0 专用管理员，不能直接当作未来 RLS 业务账号。

重复 bootstrap 必须保留已有运行环境并核对锁文件；部分安装明确报错，不自动删除或覆盖。一次真实复跑暴露了 micromamba create 重建已有 prefix 的危险行为，导致测试实例停止；修复后新增回归测试。数据目录与二进制目录分离，原数据已恢复。

## 影响与限制

这不是生产部署选择变更。Python + FastAPI + LangGraph + PostgreSQL/pgvector + Redis/Celery + Next.js 方向保持。现有 Redis 5.0.14.1 仅做只读 PING，没有改配置或清空；Celery、Next.js、MinIO、OIDC 未安装或验证。不能把“Node 命令可执行”称为 Next.js 兼容性通过。

工作期间新增的根 AGENTS.md 要求结构变更使用 Alembic：验证表现由 Alembic 1.20.0 / SQLAlchemy 2.1.5 管理，连接只用于迁移，不提前生成业务 ORM。框架自有表仍走其 setup 迁移。空数据库初始化和第二次 upgrade 已实际运行，见 results/migrations.json；原先相同的探针表通过初始迁移接管，不依赖继续手工改库。

进入队列开发前先建立可复现 Linux/Compose 环境并验证 Redis/Celery；不为当前 Windows 机器换掉推荐技术栈，也不擅自安装 Docker/WSL 系统功能。
