# syntax=docker/dockerfile:1.7

ARG PYTHON_IMAGE=python:3.14-bookworm@sha256:14e2e26c7b793c42f94c7ad224bce007f0aa7cf47e2ff92bf1e62f58fadcf1d6
ARG GO_IMAGE=golang:1.26.4-bookworm@sha256:b305420a68d0f229d91eb3b3ed9e519fcf2cf5461da4bef997bf927e8c0bfd2b
ARG RUST_IMAGE=rust:1.100.0-bookworm@sha256:ade39a710ef85f3506cffcfec3e8a24ba090badef1dff2fb798f71d878833fea
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.25@sha256:1e3808aa9023d0980e7c15b1fa7c1ac16ff35925780cf5c459858b2d693f01a9
ARG DEBIAN_SNAPSHOT=20260515T000000Z
ARG SOURCE_DATE_EPOCH=1704067200
ARG PIP_VERSION=26.1.2
ARG PACKAGING_VERSION=26.2
ARG WHEEL_VERSION=0.47.0
ARG MATURIN_VERSION=1.14.1
ARG COMETBFT_VERSION=0.40.0
ARG COMETBFT_SOURCE_URL=https://codeload.github.com/cometbft/cometbft/tar.gz/0880b4d378f347ab16e54ec677ff50d803f37d62
ARG COMETBFT_SOURCE_SHA256=c421c1461494d4e1e922a334f1899aab2f638e990a465316ed6e2437a8d71a66
ARG COMETBFT_SOURCE_COMMIT=0880b4d378f347ab16e54ec677ff50d803f37d62
ARG COMETBFT_ABCI_FLUSH_PATCH_SHA256

FROM ${GO_IMAGE} AS cometbft-builder

ARG DEBIAN_SNAPSHOT
ARG COMETBFT_VERSION
ARG COMETBFT_SOURCE_URL
ARG COMETBFT_SOURCE_SHA256
ARG COMETBFT_SOURCE_COMMIT
ARG COMETBFT_ABCI_FLUSH_PATCH_SHA256
ARG TARGETOS=linux
ARG TARGETARCH

ENV CGO_ENABLED=0 GOTOOLCHAIN=local

RUN set -eux; \
    printf 'Acquire::Check-Valid-Until "false";\nAcquire::Retries "3";\n' > /etc/apt/apt.conf.d/99snapshot; \
    printf 'Types: deb\nURIs: http://snapshot.debian.org/archive/debian/%s/\nSuites: bookworm bookworm-updates\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n\nTypes: deb\nURIs: http://snapshot.debian.org/archive/debian-security/%s/\nSuites: bookworm-security\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n' "${DEBIAN_SNAPSHOT}" "${DEBIAN_SNAPSHOT}" > /etc/apt/sources.list.d/debian.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
    ca-certificates \
    patch \
    tar \
    wget; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /tmp

COPY docker/cometbft-abci-flush-2ms.patch /usr/local/bin/cometbft-abci-flush-2ms.patch
COPY docker/prepare-cometbft-source.sh /usr/local/bin/prepare-cometbft-source
RUN wget -O /tmp/cometbft.tar.gz "${COMETBFT_SOURCE_URL}" \
    && /usr/local/bin/prepare-cometbft-source /tmp/cometbft.tar.gz /tmp/cometbft-src \
    && rm -f /tmp/cometbft.tar.gz

COPY docker/node-store-inspect /tmp/node-store-inspect
COPY docker/validator-key /tmp/validator-key

WORKDIR /tmp/cometbft-src
RUN --mount=type=cache,target=/go/pkg/mod \
    --mount=type=cache,target=/root/.cache/go-build \
    go version \
    && GOMAXPROCS=2 go test -count=1 -p 2 ./abci/client ./libs/timer \
    && GOMAXPROCS=2 go test -count=1 -p 2 /tmp/node-store-inspect/main.go /tmp/node-store-inspect/main_test.go \
    && GOOS="${TARGETOS}" GOARCH="${TARGETARCH}" GOMAXPROCS=2 \
    go build -trimpath -buildvcs=false \
    -ldflags="-s -w -buildid= -X github.com/cometbft/cometbft/version.TMGitCommitHash=$(cat xian-cometbft-build-id)" \
    -p 2 -o /out/cometbft ./cmd/cometbft \
    && GOOS="${TARGETOS}" GOARCH="${TARGETARCH}" GOMAXPROCS=2 \
    go build -trimpath -buildvcs=false -ldflags="-s -w -buildid=" \
    -p 2 -o /out/xian-node-store-inspect /tmp/node-store-inspect/main.go \
    && GOOS="${TARGETOS}" GOARCH="${TARGETARCH}" GOMAXPROCS=2 \
    go build -trimpath -buildvcs=false -ldflags="-s -w -buildid=" \
    -p 2 -o /out/xian-validator-key /tmp/validator-key/main.go \
    && cp xian-cometbft-provenance.json /out/cometbft-provenance.json

FROM ${RUST_IMAGE} AS rust-toolchain

FROM rust-toolchain AS malachite-builder

ARG MALACHITE_VERSION=
ARG MALACHITE_CARGO_LOCK_SHA256=
WORKDIR /src/malachite-node
COPY --from=xian-abci malachite-node/Cargo.toml malachite-node/Cargo.lock malachite-node/build.rs ./
COPY --from=xian-abci malachite-node/transport ./transport
COPY --from=xian-abci malachite-node/patches ./patches
COPY --from=xian-abci malachite-node/src ./src
COPY --from=xian-abci protos /src/protos

RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    set -eu; \
    if [ -n "${MALACHITE_CARGO_LOCK_SHA256}" ]; then \
        echo "${MALACHITE_CARGO_LOCK_SHA256}  Cargo.lock" | sha256sum -c -; \
    fi; \
    cargo fetch --locked; \
    RUSTFLAGS="--remap-path-prefix=/src=." cargo build --frozen --release; \
    install -D target/release/xian-malachite /out/xian-malachite; \
    if [ -n "${MALACHITE_VERSION}" ]; then \
        test "$(/out/xian-malachite --version)" = "xian-malachite ${MALACHITE_VERSION}"; \
    fi

FROM ${UV_IMAGE} AS uv-bin

FROM ${PYTHON_IMAGE} AS python-wheel-builder

ARG DEBIAN_SNAPSHOT
ARG SOURCE_DATE_EPOCH
ARG PIP_VERSION
ARG PACKAGING_VERSION
ARG WHEEL_VERSION
ARG MATURIN_VERSION

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONHASHSEED=0 \
    SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}

RUN set -eux; \
    printf 'Acquire::Check-Valid-Until "false";\nAcquire::Retries "3";\n' > /etc/apt/apt.conf.d/99snapshot; \
    printf 'Types: deb\nURIs: http://snapshot.debian.org/archive/debian/%s/\nSuites: bookworm bookworm-updates\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n\nTypes: deb\nURIs: http://snapshot.debian.org/archive/debian-security/%s/\nSuites: bookworm-security\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n' "${DEBIAN_SNAPSHOT}" "${DEBIAN_SNAPSHOT}" > /etc/apt/sources.list.d/debian.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
    build-essential; \
    rm -rf /var/lib/apt/lists/*

ENV CARGO_HOME=/usr/local/cargo \
    RUSTUP_HOME=/usr/local/rustup \
    PATH=/usr/local/cargo/bin:${PATH}

WORKDIR /tmp/build

COPY --from=rust-toolchain /usr/local/cargo /usr/local/cargo
COPY --from=rust-toolchain /usr/local/rustup /usr/local/rustup
COPY docker/python-runtime-requirements.txt /tmp/build/python-runtime-requirements.txt

RUN python -m pip install --upgrade \
    pip=="${PIP_VERSION}" \
    packaging=="${PACKAGING_VERSION}" \
    wheel=="${WHEEL_VERSION}" \
    maturin=="${MATURIN_VERSION}" \
    && python -m pip download --require-hashes --dest /tmp/wheels \
    -r /tmp/build/python-runtime-requirements.txt

COPY --from=xian-py . /tmp/build/xian-py
COPY --from=xian-contracting . /tmp/build/xian-contracting

RUN python -m pip wheel --no-deps --wheel-dir /tmp/wheels /tmp/build/xian-contracting/packages/xian-accounts \
    && python -m pip wheel --no-deps --wheel-dir /tmp/wheels /tmp/build/xian-contracting/packages/xian-compiler-core \
    && python -m pip wheel --no-deps --wheel-dir /tmp/wheels /tmp/build/xian-contracting/packages/xian-runtime-types \
    && python -m pip wheel --no-deps --wheel-dir /tmp/wheels /tmp/build/xian-contracting/packages/xian-vm-core \
    && python -m pip wheel --no-deps --wheel-dir /tmp/wheels /tmp/build/xian-py \
    && python -m pip wheel --no-deps --wheel-dir /tmp/wheels /tmp/build/xian-contracting

# Reuse dependency wheels when the ABCI checkout changes.
COPY --from=xian-abci . /tmp/build/xian-abci
RUN python -m pip wheel --no-deps --wheel-dir /tmp/wheels /tmp/build/xian-abci

FROM ${PYTHON_IMAGE} AS app-base

ARG DEBIAN_SNAPSHOT
ARG SOURCE_DATE_EPOCH

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONHASHSEED=0 \
    SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH} \
    XIAN_CONFIGS_DIR=/opt/xian-configs

RUN set -eux; \
    printf 'Acquire::Check-Valid-Until "false";\nAcquire::Retries "3";\n' > /etc/apt/apt.conf.d/99snapshot; \
    printf 'Types: deb\nURIs: http://snapshot.debian.org/archive/debian/%s/\nSuites: bookworm bookworm-updates\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n\nTypes: deb\nURIs: http://snapshot.debian.org/archive/debian-security/%s/\nSuites: bookworm-security\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n' "${DEBIAN_SNAPSHOT}" "${DEBIAN_SNAPSHOT}" > /etc/apt/sources.list.d/debian.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
    bash \
    ca-certificates \
    curl \
    procps \
    wget \
    xz-utils; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/*; \
    rm -f /var/log/apt/* /var/log/dpkg.log /var/log/alternatives.log; \
    rm -f /var/cache/ldconfig/aux-cache

WORKDIR /opt/xian

COPY --from=uv-bin /uv /uvx /bin/

RUN mkdir -p /opt/xian-configs
COPY --from=xian-configs README.md /opt/xian-configs/README.md
COPY --from=xian-configs contracts /opt/xian-configs/contracts
COPY --from=xian-configs networks /opt/xian-configs/networks
COPY --from=xian-configs templates /opt/xian-configs/templates
COPY --from=python-wheel-builder /tmp/wheels /tmp/wheels
COPY --from=python-wheel-builder /tmp/build/python-runtime-requirements.txt /tmp/python-runtime-requirements.txt
# Release image reproducibility: uv injects two non-deterministic artifacts into
# this layer that `rewrite-timestamp` cannot normalize (they are bytes *inside*
# files, not filesystem mtimes), and they were the sole source of release rootfs
# drift:
#   1. its package cache under /root/.cache/uv (content-addressed, random names)
#   2. a per-package <dist-info>/uv_cache.json carrying a wall-clock install
#      timestamp (written for every --find-links install regardless of --no-cache
#      or --link-mode), whose hash also perturbs the package RECORD.
# --no-cache keeps (1) out of the image; the post-install cleanup removes (2) and
# strips its now-stale RECORD entries so the layer is byte-identical every build.
RUN uv pip install --system --no-cache --no-index --find-links /tmp/wheels --require-hashes \
    -r /tmp/python-runtime-requirements.txt \
    && uv pip install --system --no-cache --no-index --find-links /tmp/wheels --no-deps \
    /tmp/wheels/xian_tech_accounts-*.whl \
    /tmp/wheels/xian_tech_compiler_core-*.whl \
    /tmp/wheels/xian_tech_runtime_types-*.whl \
    /tmp/wheels/xian_tech_vm_core-*.whl \
    /tmp/wheels/xian_tech_py-*.whl \
    /tmp/wheels/xian_tech_contracting-*.whl \
    /tmp/wheels/xian_tech_abci-*.whl \
    && rm -rf /tmp/wheels /tmp/python-runtime-requirements.txt /root/.cache/uv \
    && find /usr/local/lib -name uv_cache.json -delete \
    && find /usr/local/lib -name RECORD -exec sed -i '/uv_cache\.json,/d' {} +

# Isolated simulation workers must not recompile the interpreter and installed
# packages on every request. Keep runtime cache writes disabled, retain asserts,
# and use source hashes rather than build timestamps for reproducible bytecode.
RUN python - <<'PY'
import compileall
import py_compile
import sysconfig

if not compileall.compile_dir(
    sysconfig.get_path("stdlib"),
    quiet=1,
    force=True,
    optimize=0,
    invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
):
    raise SystemExit("Python runtime bytecode compilation failed")
PY

FROM app-base AS node-base

ARG COMETBFT_VERSION
ARG COMETBFT_SOURCE_COMMIT
ARG COMETBFT_ABCI_FLUSH_PATCH_SHA256
LABEL org.xian.consensus.engine="cometbft" \
    org.xian.cometbft.version="${COMETBFT_VERSION}" \
    org.xian.cometbft.source.commit="${COMETBFT_SOURCE_COMMIT}" \
    org.xian.cometbft.abci-flush-patch.sha256="${COMETBFT_ABCI_FLUSH_PATCH_SHA256}"
COPY --from=cometbft-builder /out/cometbft /usr/local/bin/cometbft
COPY --from=cometbft-builder /out/xian-validator-key /usr/local/bin/xian-validator-key
COPY --from=cometbft-builder /out/xian-node-store-inspect /usr/local/bin/xian-node-store-inspect
COPY --chmod=0755 scripts/node_store_runtime_guard.py /usr/local/bin/xian-node-store-check-stopped
COPY --from=cometbft-builder /out/cometbft-provenance.json /usr/local/share/xian/cometbft-provenance.json

FROM node-base AS integrated

ARG S6_OVERLAY_VERSION=3.2.3.0
ARG S6_OVERLAY_NOARCH_SHA256=b720f9d9340efc8bb07528b9743813c836e4b02f8693d90241f047998b4c53cf
ARG S6_OVERLAY_X86_64_SHA256=a93f02882c6ed46b21e7adb5c0add86154f01236c93cd82c7d682722e8840563
ARG S6_OVERLAY_AARCH64_SHA256=0952056ff913482163cc30e35b2e944b507ba1025d78f5becbb89367bf344581
ARG TARGETARCH

RUN case "${TARGETARCH}" in \
        amd64) S6_ARCH="x86_64"; S6_ARCH_SHA256="${S6_OVERLAY_X86_64_SHA256}" ;; \
        arm64) S6_ARCH="aarch64"; S6_ARCH_SHA256="${S6_OVERLAY_AARCH64_SHA256}" ;; \
        *) echo "Unsupported architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
    && wget --no-hsts -O /tmp/s6-overlay-noarch.tar.xz \
        "https://github.com/just-containers/s6-overlay/releases/download/v${S6_OVERLAY_VERSION}/s6-overlay-noarch.tar.xz" \
    && wget --no-hsts -O /tmp/s6-overlay-${S6_ARCH}.tar.xz \
        "https://github.com/just-containers/s6-overlay/releases/download/v${S6_OVERLAY_VERSION}/s6-overlay-${S6_ARCH}.tar.xz" \
    && echo "${S6_OVERLAY_NOARCH_SHA256}  /tmp/s6-overlay-noarch.tar.xz" | sha256sum -c - \
    && echo "${S6_ARCH_SHA256}  /tmp/s6-overlay-${S6_ARCH}.tar.xz" | sha256sum -c - \
    && tar -C / -Jxpf /tmp/s6-overlay-noarch.tar.xz \
    && tar -C / -Jxpf /tmp/s6-overlay-${S6_ARCH}.tar.xz \
    && rm -f \
        /root/.wget-hsts \
        /tmp/s6-overlay-noarch.tar.xz \
        /tmp/s6-overlay-${S6_ARCH}.tar.xz

COPY docker/s6-overlay/ /

WORKDIR /opt/xian
ENTRYPOINT ["/init"]

FROM node-base AS dev

RUN uv pip install --system pytest parameterized

WORKDIR /workspace
CMD ["/bin/bash"]

FROM app-base AS integrated-malachite

ARG MALACHITE_VERSION=
ARG MALACHITE_CARGO_LOCK_SHA256=
LABEL org.xian.consensus.engine="malachite" \
    org.xian.malachite.version="${MALACHITE_VERSION}" \
    org.xian.malachite.cargo-lock.sha256="${MALACHITE_CARGO_LOCK_SHA256}"
COPY --from=malachite-builder /out/xian-malachite /usr/local/bin/xian-malachite
COPY --chmod=0755 docker/malachite/run-node.sh /usr/local/bin/xian-malachite-service
ENTRYPOINT ["/usr/local/bin/xian-malachite-service"]
