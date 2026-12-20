# syntax=docker/dockerfile:1

FROM --platform=$BUILDPLATFORM node:24-bookworm-slim AS web-builder

RUN corepack enable && corepack prepare pnpm@10.33.0 --activate

WORKDIR /build/web
COPY web/package.json web/pnpm-lock.yaml ./
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store \
    pnpm install --frozen-lockfile --store-dir /pnpm/store

COPY web/ ./
RUN pnpm exec vitest run tests/local-discover-search.test.ts tests/local-presence.test.tsx tests/local-playback.test.tsx tests/auth-routing.test.tsx \
    tests/viewer-shell.test.tsx tests/access-gate.test.tsx tests/movie-detail-dialog.test.tsx tests/movie-detail-content.test.tsx \
    tests/movie-detail-trigger.test.tsx && pnpm build

# The feature-branch workflow can export the already-tested UI for inspection.
FROM scratch AS web-export
COPY --from=web-builder /build/web/dist /dist

FROM --platform=$BUILDPLATFORM golang:1.27-bookworm AS server-builder

ARG TARGETOS
ARG TARGETARCH

ENV CGO_ENABLED=0 GOTOOLCHAIN=local
WORKDIR /build

COPY go.mod go.sum ./
RUN --mount=type=cache,target=/go/pkg/mod go mod download

COPY cmd ./cmd
COPY internal ./internal
COPY embed.go embed_dev.go ./
COPY --from=web-builder /build/web/dist ./web/dist
RUN --mount=type=cache,target=/go/pkg/mod \
    --mount=type=cache,target=/root/.cache/go-build \
    go test -v -mod=readonly ./internal/api -run '^TestAvdanyu' && \
    GOOS=$TARGETOS GOARCH=$TARGETARCH go build -mod=readonly -trimpath -ldflags="-s -w" -o /out/miyabi ./cmd

FROM scratch AS runtime

WORKDIR /app
COPY --from=server-builder /out/miyabi /app/miyabi
COPY LICENSE /app/LICENSE
# The static binary still needs CA certificates for HTTPS and tzdata for TZ.
COPY --from=server-builder /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=server-builder /usr/share/zoneinfo /usr/share/zoneinfo

ENV MIYABI_LISTEN=":8080" MIYABI_DATA_DIR="/app/data" MIYABI_LOG_LEVEL="info"

VOLUME ["/app/data"]
EXPOSE 8080

ENTRYPOINT ["/app/miyabi"]

ARG VERSION=dev
ARG REVISION=unknown

LABEL org.opencontainers.image.title="Miyabi" \
      org.opencontainers.image.description="Self-hosted Jav media manager with 115/Guangya playback, scraping, subscriptions and Emby support" \
      org.opencontainers.image.source="https://github.com/ppxb/miyabi" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}"
