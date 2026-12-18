# Docker

## Purpose
- This folder contains the image definitions used by the Xian runtime stack.

## Contents
- node image definitions
- PostGraphile image support
- `s6-overlay` support assets

## Notes
- Keep runtime-image changes aligned with release manifests and smoke coverage.


## Public GraphQL

The image runs the readiness proxy by default through
`/usr/src/app/start-postgraphile.sh`. For the Compose BDS overlay, enable
`XIAN_BDS_ENABLED=1` and `XIAN_PUBLIC_QUERY_ENABLED=1` even if an external
TLS proxy connects over loopback. Non-loopback publication also forces the
gate. Private loopback mode with public queries disabled uses the development
CLI and must stay private. Expose only the gated port. Disable response caching
and stale-on-error behavior at every upstream HTTP cache.

For a separate native node, supply `POSTGRAPHILE_RPC_URL` pointing to its
private RPC and `POSTGRAPHILE_CONNECTION` for its dedicated read-only role.
Use direct PostgreSQL sessions to a single database. Do not put a transaction
pooler or a load-balanced set of replicas between the reader and the writer.
The proxy uses a fresh session name that BDS verifies in `pg_stat_activity`.
For a launch, pin the accepted canonical genesis SHA-256 in
`XIAN_POSTGRAPHILE_GENESIS_SHA256` (standalone image variable
`POSTGRAPHILE_GENESIS_SHA256`). Use the digest from `xian.node_setup.genesis_sha256`.
Without a pin, the proxy still checks that BDS and the node share a genesis.

Only port 5000 accepts HTTP. The in-process PostGraphile server has no
separate listener. Use `GET /readyz` for routing. Expect 503 during schema
construction, lag and outages. Readiness requires a current node and proxy,
readable relations, a healthy verified index at schema 10 and matching
chain, block height and hash. One fresh challenge after 100 ms allows a
just-committed block to finish indexing. Both attempts share a 1.5 s deadline.
Concurrent requests may share an active probe. Completed successes are never
cached. Monitor stalled consensus separately because local agreement cannot
detect an isolated node whose head stopped advancing.

### Rehearsal

Use current sibling checkouts, the stack development environment, Docker and
the local release binary. Run this separately from other five-node suites.

```bash
docker build -f docker/postgraphile.Dockerfile -t xian-postgraphile:local .
XIAN_SYSTEM_CONTRACTS_ROOT="$PWD/../xian-configs/contracts" \
  uv run --locked python scripts/rehearse-graphql.py --image xian-postgraphile:local
```

The runner accepts `--malachite-node-bin` and `--port-offset`. It owns five
disposable validators and a new PostgreSQL 18.7 database, checks 500 chi per
XIAN, tests mismatched metadata and sessions, revokes a reader grant, stalls
index writes, stops PostgreSQL and stops the RPC node. It checks an indexed
transfer committed during the outage and compares application hashes and
block results after recovery. It removes its temporary network on exit.

## Upstream CometBFT and store inspection

The host tools and node image build stock CometBFT 0.40.0 from the official
source archive pinned by commit and SHA-256 in the release manifest.

Inspect the running executable with `cometbft version`. The stock build reports
`0.39.0+<upstream-commit>` because the upstream source supplies the `0.39.0`
prefix. The image also carries `/usr/local/share/xian/cometbft-provenance.json`
and the labels `org.xian.cometbft.version` and `org.xian.cometbft.source.commit`.
An explicitly pinned `cometbft_abci_flush_patch_sha256` can reproduce a
historical build. Its version adds `.xian.<full-patch-sha256>` and the image
records the digest in `org.xian.cometbft.abci-flush-patch.sha256`.

The separate [`node-store-inspect`](node-store-inspect/README.md) utility links
against the pinned CometBFT libraries and is tested during image construction. It
checks stopped native stores before a full-store archive is published or
restored; it does not change CometBFT consensus or database behavior. The Python
verifier additionally binds the app checkpoint and trusted signed manifest.
