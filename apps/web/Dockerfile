# 固定 Node 基础镜像版本，保证 Web 构建环境一致。
FROM node:24.21.0-bookworm-slim@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20 AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
# 根据仓库中的 lock 文件精确安装 npm 依赖。
COPY package.json package-lock.json .npmrc ./
RUN npm ci
COPY . .
# 浏览器可见的构建参数会写入生成的 Web 资源包。
ARG NEXT_PUBLIC_API_ORIGIN
ARG NEXT_PUBLIC_CR_AUTH_MODE
ARG NEXT_PUBLIC_CR_ALLOW_INSECURE_LOOPBACK
RUN npm run build

# 运行阶段只包含 Next.js standalone 产物和静态资源。
FROM node:24.21.0-bookworm-slim@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20 AS runtime
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
# 使用非 root 用户运行 Web 进程。
USER node
CMD ["node", "server.js"]
