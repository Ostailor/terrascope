# Build with frontend/ as the context.
FROM node:24-bookworm-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_STANDALONE=1
COPY package.json package-lock.json ./
COPY scripts/ ./scripts/
RUN npm ci --no-audit --no-fund
COPY . .
ARG NEXT_PUBLIC_CESIUM_ION_TOKEN
RUN npm run build && test -s public/cesium/Cesium.js \
    && test -s public/cesium/Widgets/widgets.css \
    && test -d public/cesium/Assets && test -d public/cesium/Workers \
    && test -d public/cesium/ThirdParty

FROM node:24-bookworm-slim AS web
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public
EXPOSE 3000
USER node
HEALTHCHECK --interval=15s --start-period=10s --timeout=5s --retries=4 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:'+process.env.PORT+'/api/health').then(async r=>process.exit(r.ok && (await r.json()).ready ? 0 : 1)).catch(()=>process.exit(1))"]
CMD ["node", "server.js"]
