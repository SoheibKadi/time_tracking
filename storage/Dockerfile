# MinIO archived its open-source (AGPL-3.0) repository in April 2026 and
# no longer provides public pre-built Docker images.
# This builds from the last community release tag.
FROM golang:1.24-alpine AS builder

RUN apk add --no-cache git ca-certificates

WORKDIR /src

ENV CGO_ENABLED=0 \
    GOTOOLCHAIN=local

RUN git clone --depth 1 \
        --branch RELEASE.2025-10-15T17-29-55Z \
        https://github.com/minio/minio.git . && \
    go build -trimpath -o /minio .

FROM alpine:3.20

RUN apk add --no-cache ca-certificates curl

COPY --from=builder /minio /usr/local/bin/minio

EXPOSE 9000 9001

ENTRYPOINT ["minio"]
