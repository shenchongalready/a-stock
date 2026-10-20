ARG NODE_IMAGE=node:22.17.0-bookworm-slim
ARG CADDY_IMAGE=caddy:2.10.0-alpine

FROM ${NODE_IMAGE} AS build
ARG NPM_VERSION=11.16.0
ARG TARGETARCH
WORKDIR /app

RUN --mount=type=cache,id=astock-web-npm-node22-npm11-${TARGETARCH},target=/root/.npm,sharing=locked \
    npm install --global npm@${NPM_VERSION} \
      --registry=https://registry.npmjs.org/ \
      --ignore-scripts

RUN test "$(node --version)" = "v22.17.0" \
    && test "$(npm --version)" = "11.16.0"

COPY package.json package-lock.json .npmrc .node-version Dockerfile ./
COPY scripts ./scripts
RUN npm run deps:policy
RUN --mount=type=cache,id=astock-web-npm-node22-npm11-${TARGETARCH},target=/root/.npm,sharing=locked \
    npm ci

COPY . .
RUN npm run build

FROM ${CADDY_IMAGE}

ARG ASTOCK_RELEASE_ID=development
ARG ASTOCK_SOURCE_URL=""

LABEL org.opencontainers.image.title="A-stock web" \
      org.opencontainers.image.description="Vite SPA served by Caddy" \
      org.opencontainers.image.revision="${ASTOCK_RELEASE_ID}" \
      org.opencontainers.image.source="${ASTOCK_SOURCE_URL}"

ENV ASTOCK_RELEASE_ID="${ASTOCK_RELEASE_ID}"

COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv

EXPOSE 80 443 443/udp

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1:2019/config/ || exit 1
