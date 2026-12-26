# Pinned Node base image for reproducible Web builds.
FROM node:24.21.0-bookworm-slim@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20 AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
# Install the exact npm dependency graph from the checked-in lock file.
COPY package.json package-lock.json .npmrc ./
RUN npm ci
COPY . .
# Browser-visible build arguments are embedded into the generated Web bundle.
ARG NEXT_PUBLIC_API_ORIGIN
ARG NEXT_PUBLIC_CR_AUTH_MODE
ARG NEXT_PUBLIC_CR_ALLOW_INSECURE_LOOPBACK
RUN npm run build

# Runtime stage contains only the standalone Next.js output and static assets.
FROM node:24.21.0-bookworm-slim@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20 AS runtime
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
# Run the Web process without root privileges.
USER node
CMD ["node", "server.js"]
