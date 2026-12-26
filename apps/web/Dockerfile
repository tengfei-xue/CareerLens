# 构建阶段
FROM node:24.21.0-bookworm-slim@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20 AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
# 按 lock 文件安装依赖
COPY package.json package-lock.json .npmrc ./
RUN npm ci
COPY . .
# 浏览器公开变量（构建时写入）
ARG next_public_api_origin
ARG next_public_auth_mode
ARG next_public_allow_insecure_loopback
RUN npm run build

# 运行阶段
FROM node:24.21.0-bookworm-slim@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20 AS runtime
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
# 非 root 运行
USER node
CMD ["node", "server.js"]
