# Unsigned validator qualification from the current sibling checkouts.
ARG RUST_IMAGE=rust:1.100.0-bookworm@sha256:ade39a710ef85f3506cffcfec3e8a24ba090badef1dff2fb798f71d878833fea
ARG RUNTIME_IMAGE=debian:bookworm-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c
FROM ${RUST_IMAGE} AS builder
ARG CARGO_BUILD_JOBS
WORKDIR /src/xian-abci
COPY --from=xian-abci --parents protos src/abci/__init__.py malachite-node/Cargo.* malachite-node/build.rs malachite-node/src malachite-node/transport malachite-node/patches ./
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    cargo build --locked --release --manifest-path malachite-node/Cargo.toml && \
    install -D malachite-node/target/release/xian-malachite /out/xian-malachite

COPY --from=xian-abci --parents native-app/Cargo.* native-app/build.rs native-app/src ./
COPY --from=xian-contracting --parents packages/*/Cargo.toml packages/*/src packages/*/patches \
    packages/xian-matrict/native packages/xian-vm-core/build.rs packages/xian-vm-core/vendor \
    src/contracting/contracts/submission_source.s.py /src/xian-contracting/
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    cargo build --locked --release --manifest-path native-app/Cargo.toml && \
    install native-app/target/release/xian-replay /out/xian-replay

FROM ${RUNTIME_IMAGE} AS validator
COPY --from=builder /out/ /usr/local/bin/
COPY --chmod=0755 docker/malachite/run-validator.sh /usr/local/bin/xian-validator
RUN install -d -m 0700 -o 10001 -g 10001 /var/lib/xian/malachite
ARG VALIDATOR_MANIFEST_SHA256
RUN test "${#VALIDATOR_MANIFEST_SHA256}" -eq 64
LABEL org.xian.consensus.engine=malachite \
    io.xian.runtime=native \
    io.xian.release.manifest-sha=${VALIDATOR_MANIFEST_SHA256}
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/xian-validator"]
