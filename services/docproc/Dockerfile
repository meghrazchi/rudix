# syntax=docker/dockerfile:1.7
# rudix-docproc image (v1.5.0, R15-02; OCR R15-04). Stages: builder -> pdfium -> runtime.
# Base images are pinned by digest; the tag is kept for readability. Refresh with
# `docker buildx imagetools inspect <image>`. The Rust version matches rust-toolchain.toml.

FROM rust:1.96.0-slim-trixie@sha256:c37af730be4fd8104cbf9aedbd6ab259e51ca2d5437817a0f8680edf66ac6c28 AS builder

# The toolchain file asks for clippy and rustfmt; the image build needs neither.
# BINDGEN_EXTRA_CLANG_ARGS makes Leptonica's l_atomic a plain int (same size and alignment
# as atomic_int) so bindgen does not depend on which clang stdatomic.h it finds first; the
# CI docproc and fuzz jobs set the same value.
ENV RUSTUP_TOOLCHAIN=1.96.0 \
    CARGO_TERM_COLOR=never \
    BINDGEN_EXTRA_CLANG_ARGS=-D__STDC_NO_ATOMICS__

# Tesseract and Leptonica headers for leptess (bindgen needs libclang; pkg-config finds the
# libraries). The runtime stage installs the matching shared libraries (R15-04).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        clang \
        libclang-dev \
        pkg-config \
        libtesseract-dev \
        libleptonica-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY Cargo.toml Cargo.lock rust-toolchain.toml ./
COPY crates ./crates

RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/target \
    cargo build --release --locked -p docproc-api \
    && install -D -m 0755 target/release/rudix-docproc /out/rudix-docproc

# PDFium (BSD-3-Clause / Apache-2.0) from bblanchon/pdfium-binaries, pinned release and
# SHA-256 per architecture. pdfium-render binds it at run time (DOCPROC_PDFIUM_LIBRARY).
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS pdfium

ARG TARGETARCH
ARG PDFIUM_RELEASE=chromium/8193
ARG PDFIUM_SHA256_AMD64=36c4e0662cd8189e43a67632dc39ed895ff80d68d51213058f17cc2d186845d3
ARG PDFIUM_SHA256_ARM64=b1277515589da87eff56325f56cbd2cf1c7e5a0cf9ab5ef82af46f3690d36792

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) asset=pdfium-linux-x64.tgz; sum="${PDFIUM_SHA256_AMD64}" ;; \
      arm64) asset=pdfium-linux-arm64.tgz; sum="${PDFIUM_SHA256_ARM64}" ;; \
      *) echo "unsupported architecture ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --proto '=https' --tlsv1.2 -o /tmp/pdfium.tgz \
      "https://github.com/bblanchon/pdfium-binaries/releases/download/${PDFIUM_RELEASE}/${asset}"; \
    echo "${sum}  /tmp/pdfium.tgz" | sha256sum -c -; \
    mkdir -p /opt/pdfium; \
    tar -xzf /tmp/pdfium.tgz -C /opt/pdfium; \
    test -f /opt/pdfium/lib/libpdfium.so; \
    rm -rf /tmp/pdfium.tgz /opt/pdfium/include /opt/pdfium/*.cmake /opt/pdfium/args.gn

FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS runtime

# Tesseract with the same traineddata as the worker image, so OCR output matches the Python
# path (R15-04 parity): eng, ara, fas, plus deu, spa, fra for the F232 language mapping
# (ocr_language_config.py). No shell tools beyond the base image.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        libtesseract5 \
        tesseract-ocr-eng \
        tesseract-ocr-ara \
        tesseract-ocr-fas \
        tesseract-ocr-deu \
        tesseract-ocr-spa \
        tesseract-ocr-fra \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 rudix \
    && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin rudix

# The library plus its licence files.
COPY --from=pdfium /opt/pdfium /opt/pdfium
COPY --from=builder /out/rudix-docproc /usr/local/bin/rudix-docproc

# OMP_THREAD_LIMIT=1: the service parallelizes across pages (DOCPROC_OCR_THREADS); Debian's
# Tesseract would otherwise start its own OpenMP threads per page and oversubscribe the CPUs.
ENV DOCPROC_BIND_ADDR=0.0.0.0:8091 \
    DOCPROC_METRICS_BIND_ADDR=0.0.0.0:9091 \
    DOCPROC_PDFIUM_LIBRARY=/opt/pdfium/lib/libpdfium.so \
    DOCPROC_LOG_FORMAT=json \
    OMP_THREAD_LIMIT=1

# Runs as non-root with a read-only root filesystem (compose and Helm set it); the binary
# writes nothing to disk.
USER 10001

EXPOSE 8091 9091

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["/usr/local/bin/rudix-docproc", "healthcheck"]

ENTRYPOINT ["/usr/local/bin/rudix-docproc"]
