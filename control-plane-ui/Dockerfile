# Production image: build once, serve the standalone Next.js server.
# Local hot-reload continues via docker-compose.dev.yml (`next dev`).

FROM node:22-alpine AS deps
WORKDIR /app
RUN corepack enable && corepack prepare pnpm@9.15.0 --activate
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

FROM node:22-alpine AS builder
WORKDIR /app
RUN corepack enable && corepack prepare pnpm@9.15.0 --activate
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# Bake public env at build time (Next.js inlines NEXT_PUBLIC_* during `next build`).
# Everything inlined is readable by any browser: never pass a secret this way.
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8001
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
# Fixed empty, with no matching ARG, so a build argument cannot inject it.
ENV NEXT_PUBLIC_ADMIN_TOKEN=""
ENV NEXT_TELEMETRY_DISABLED=1
# Emit .next/standalone: the server plus only the modules it needs at runtime.
ENV NEXT_OUTPUT=standalone

# Next.js apps may omit `public/`; ensure it exists for the runner COPY.
RUN mkdir -p public && pnpm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
ENV PORT=3000
ENV HOSTNAME=0.0.0.0

# The server runs on plain `node`. Remove the package managers bundled with the base image
# (npm, corepack, yarn) so their dependencies are not shipped or scanned as part of RaiCentral.
# Apply Alpine security updates published since the base image was built.
RUN apk upgrade --no-cache \
  && rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx \
      /usr/local/bin/corepack /usr/local/bin/yarn /usr/local/bin/yarnpkg /opt/yarn-* \
  && addgroup -S nodejs && adduser -S nextjs -G nodejs

COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --from=builder --chown=nextjs:nodejs /app/public ./public

USER nextjs
EXPOSE 3000

CMD ["node", "server.js"]
