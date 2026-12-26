# syntax=docker/dockerfile:1.7

ARG PYTHON_IMAGE=python:3.14-bookworm@sha256:14e2e26c7b793c42f94c7ad224bce007f0aa7cf47e2ff92bf1e62f58fadcf1d6
ARG RUST_IMAGE=rust:1.100.0-bookworm@sha256:ade39a710ef85f3506cffcfec3e8a24ba090badef1dff2fb798f71d878833fea
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.25@sha256:1e3808aa9023d0980e7c15b1fa7c1ac16ff35925780cf5c459858b2d693f01a9
ARG DEBIAN_SNAPSHOT=20260515T000000Z
ARG SOURCE_DATE_EPOCH=1704067200
ARG PIP_VERSION=26.1.2
ARG PACKAGING_VERSION=26.2
ARG SETUPTOOLS_VERSION=84.2.1
ARG WHEEL_VERSION=0.47.0
ARG MATURIN_VERSION=1.14.1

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
COPY --from=xian-abci src/abci/__init__.py /src/src/abci/__init__.py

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
ARG SETUPTOOLS_VERSION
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
    setuptools=="${SETUPTOOLS_VERSION}" \
    wheel=="${WHEEL_VERSION}" \
    maturin=="${MATURIN_VERSION}" \
    && python -m pip download --require-hashes --dest /tmp/wheels \
    -r /tmp/build/python-runtime-requirements.txt

COPY --from=xian-py . /tmp/build/xian-py
COPY --from=xian-contracting . /tmp/build/xian-contracting

# Build with the tools installed above. An isolated build takes the newest ones
# from PyPI, so a tool released between two builds changes the image.
RUN python -m pip wheel --no-deps --no-build-isolation --check-build-dependencies \
    --wheel-dir /tmp/wheels \
    /tmp/build/xian-contracting/packages/xian-accounts \
    /tmp/build/xian-contracting/packages/xian-compiler-core \
    /tmp/build/xian-contracting/packages/xian-runtime-types \
    /tmp/build/xian-contracting/packages/xian-vm-core \
    /tmp/build/xian-py \
    /tmp/build/xian-contracting

# Reuse dependency wheels when the ABCI checkout changes.
COPY --from=xian-abci . /tmp/build/xian-abci
RUN python -m pip wheel --no-deps --no-build-isolation --check-build-dependencies \
    --wheel-dir /tmp/wheels /tmp/build/xian-abci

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

# A release image never carries vm-core's test protocols.
RUN --mount=type=bind,source=scripts/release_protocols.py,target=/tmp/release_protocols.py \
    python /tmp/release_protocols.py python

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

FROM app-base AS integrated-malachite

ARG MALACHITE_VERSION=
ARG MALACHITE_CARGO_LOCK_SHA256=
LABEL org.xian.consensus.engine="malachite" \
    org.xian.malachite.version="${MALACHITE_VERSION}" \
    org.xian.malachite.cargo-lock.sha256="${MALACHITE_CARGO_LOCK_SHA256}"
COPY --from=malachite-builder /out/xian-malachite /usr/local/bin/xian-malachite
COPY --chmod=0755 docker/malachite/run-node.sh /usr/local/bin/xian-malachite-service
ENTRYPOINT ["/usr/local/bin/xian-malachite-service"]
