FROM node:24.16.0-bookworm-slim@sha256:2c87ef9bd3c6a3bd4b472b4bec2ce9d16354b0c574f736c476489d09f560a203 AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm install --global pnpm@11.3.0
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/mcp-gateway/package.json apps/mcp-gateway/package.json
RUN --mount=type=cache,id=compass-pnpm,target=/pnpm/store \
    pnpm install --filter @compass/mcp-gateway --frozen-lockfile --store-dir=/pnpm/store
COPY apps/mcp-gateway apps/mcp-gateway
WORKDIR /app/apps/mcp-gateway
RUN pnpm build
USER node
ENV MCP_GATEWAY_HOST=0.0.0.0 MCP_GATEWAY_PORT=8105
EXPOSE 8105
HEALTHCHECK --interval=20s --timeout=5s CMD node -e "fetch('http://127.0.0.1:8105/readyz').then(r=>process.exit(r.ok?0:1))"
CMD ["node","dist/index.js"]
