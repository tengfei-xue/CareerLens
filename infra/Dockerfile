# CareerLens 后端镜像
# API、Worker、数据库迁移共用此镜像；前端镜像见 apps/web/Dockerfile。
# 构建上下文为仓库根目录，由 infra/compose.yaml 引用。

FROM python:3.13.2-slim-bookworm

# 运行时环境：不生成字节码、日志实时输出、uv 使用复制方式安装依赖
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy
WORKDIR /app

# 安装固定版本的 uv 包管理器
RUN pip install --no-cache-dir uv==0.11.14

# 先复制依赖清单与各子包元数据，仅安装第三方依赖，源码变动时可复用该层缓存
COPY pyproject.toml uv.lock .python-version ./
COPY packages/core/pyproject.toml ./packages/core/
COPY apps/api/pyproject.toml ./apps/api/
COPY apps/worker/pyproject.toml ./apps/worker/
RUN uv sync --locked --no-dev --no-install-project --no-install-workspace

# 复制后端源码，再安装工作区内的本地包
COPY packages ./packages
COPY apps/api ./apps/api
COPY apps/worker ./apps/worker
RUN uv sync --locked --no-dev --no-editable

# 复制数据库迁移配置与运维脚本
COPY --chmod=0644 alembic.ini memory-alembic.ini diagnostic-alembic.ini ./
COPY migrations ./migrations
COPY scripts ./scripts

# 创建非特权用户与 BYOK 密钥目录，目录属主与容器用户一致，供命名卷挂载时读写
RUN chmod -R a+rX migrations scripts && \
    groupadd --gid 10001 cr && \
    useradd --uid 10001 --gid cr --no-create-home cr && \
    mkdir -p /app/.local && \
    chown 10001:10001 /app/.local && \
    chmod 700 /app/.local
ENV PATH="/app/.venv/bin:$PATH"
USER 10001:10001

# 后端服务监听端口
EXPOSE 8000

# 默认启动 API；Worker、Dispatcher 等由 Compose 覆盖启动命令
CMD ["uvicorn", "cr_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
