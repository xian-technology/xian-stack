# Docker

## Purpose
- This folder contains the image definitions used by the Xian runtime stack.

## Contents
- `xian-node.Dockerfile`, with `malachite/run-node.sh` and `python-runtime-requirements.txt`: the
  node image
- `xian-validator.Dockerfile` and `malachite/run-validator.sh` package the
  [Python-free validator](../docs/VALIDATOR_IMAGE.md) for local qualification.
- `postgraphile.Dockerfile` and `postgraphile/`: the GraphQL image
- `postgres/`: creates the read-only database role of PostGraphile
- `contracting.Dockerfile` and `intentkit.Dockerfile`: contract tools and the optional
  IntentKit service

## Notes
- Keep runtime-image changes aligned with release manifests and smoke coverage.


## Public GraphQL

The image runs the readiness proxy by default through
`/usr/src/app/start-postgraphile.sh`. Bind the service to a private address.
Expose only the gated port and disable response caching at upstream proxies.

Set `POSTGRAPHILE_RPC_URL` to the private RPC of the node and
`POSTGRAPHILE_CONNECTION` for its dedicated read-only role. Without the RPC
the proxy exits at once.
Use direct PostgreSQL sessions to a single database. Do not put a transaction
pooler or a load-balanced set of replicas between the reader and the writer.
The proxy uses a fresh session name that BDS verifies in `pg_stat_activity`.
For a launch, pin the accepted canonical genesis SHA-256 in
`POSTGRAPHILE_GENESIS_SHA256`. Use the digest from `xian.node_setup.genesis_sha256`.
Without a pin, the proxy still checks that BDS and the node share a genesis.

Only port 5000 accepts HTTP. The in-process PostGraphile server has no
separate listener. Use `GET /readyz` for routing. Expect 503 during schema
construction, lag and outages. Readiness requires a current node and proxy,
readable relations, a healthy verified index at schema 11 and matching
chain, block height and hash. One fresh challenge after 100 ms allows a
just-committed block to finish indexing. Both attempts share a 1.5 s deadline.
Concurrent requests may share an active probe. Completed successes are never
cached. Monitor stalled consensus separately because local agreement cannot
detect an isolated node whose head stopped advancing.

### Rehearsal

Use current sibling checkouts, the stack development environment, Docker and
the local release binary. Run this separately from other five-node suites.

```bash
make graphql-rehearsal
```

`make release-safety` ends with it. The script behind it,
`scripts/rehearse-graphql.py`, accepts `--malachite-node-bin` and
`--port-offset`. It owns five
disposable validators and a new PostgreSQL 18.7 database, checks 500 chi per
XIAN, tests mismatched metadata and sessions, revokes a reader grant, stalls
index writes, stops PostgreSQL and stops the RPC node. It checks an indexed
transfer committed during the outage and compares application hashes and
block results after recovery. It removes its temporary network on exit.
