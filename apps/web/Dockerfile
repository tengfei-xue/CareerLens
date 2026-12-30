# CareerLens 前端镜像（Next.js standalone）
# 构建上下文为 apps/web 目录，由 infra/compose.yaml 的 web 服务引用。

# ===== 构建阶段 =====
FROM node:24.21.0-bookworm-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

# 先安装依赖，源码变动时可复用该层缓存
COPY package.json package-lock.json .npmrc ./
RUN npm ci

# 复制前端源码并执行生产构建
COPY . .
ARG next_public_api_origin
RUN npm run build

# ===== 运行阶段 =====
FROM node:24.21.0-bookworm-slim AS runtime
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

# 只复制 standalone 产物与静态资源，减小镜像体积
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static

# 前端服务监听端口
EXPOSE 3000

# 以非 root 用户运行
USER node
CMD ["node", "server.js"]
