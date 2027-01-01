# Changelog

The headings set the next version, see the
[changelog rules](https://github.com/xian-technology/xian-meta/blob/main/docs/REPO_CONVENTIONS.md#changelog).
Earlier releases are on [GitHub](https://github.com/xian-technology/xian-stack/releases).

## Unreleased

## 0.7.0 - 2027-01-01

### Added

- IntentKit can use additional network profiles alongside the managed localnet.
  Export each profile's RPC URL and chain ID before starting the stack.

### Changed

- The node recipe pairs ABCI 0.15.0 with contracting 1.6.0 and VM 0.5.0.
  Upgrade these together. If you supply your own native host, rebuild it
  for `xvm-host-api-3`. Existing LMDB data needs no conversion.

### Fixed

- Release verification blocks on queued and running checks even when another
  run with the same name passed. A slow success cannot hide a newer failure.
- Rebuild the PostGraphile image to pick up WebSocket reliability fixes
  in `ws` 8.23.4.
- Localnet startup and status keep a validator unready when its RPC reports
  an error, a malformed height or a readiness checkpoint older than the
  last status response, even if both requests return HTTP 200.
- Localnet commands reject damaged node indexes, peer IDs and ports in
  `network.json` before using them to read logs or connect to a validator.
  Duplicate peer IDs and listener ports can no longer make one running
  validator appear ready twice.
- The IntentKit payment test now provisions and restores a wallet on a fresh
  strict network and verifies its first transfer and x402 settlement.

## 0.6.0 - 2026-12-28

### Added

- Select Podman for local containers with `XIAN_CONTAINER_RUNTIME=podman`.
  Docker remains the default and builds the node images.
- The monitoring rule `XianStoreIntegrityFailure` reports a stored block that
  fails its integrity check.
- The full localnet E2E suite replays the whole chain of the Python validators
  with the native application and stops at the first block on which the two
  disagree. `LOCALNET_E2E_NATIVE_APP_BIN` names an existing `xian-replay`;
  without it the suite builds one.
- `monitoring/alertmanager/payout_alert.py` raises an alert for every payout from the
  treasury that waits, so that validators can still cancel a wrong one.
- The core and full localnet E2E suites check that an approved payout waits seven days
  and that its voters can cancel it.
- `scripts/launch_rehearsal.py` starts the mainnet draft with throwaway accounts and
  checks the bonus stakes of the validators and the payments of the foundation.
- The launch rehearsal and the private payment networks of the E2E suites check that a
  new account made from a phrase receives and sends at once, twice for the same price.

### Changed

- The node image runs execution revision 23 and admission revision 11. All
  validators of a network have to switch together.
- The public GraphQL endpoint counts schema queries against its limit and
  refuses answers above 32 MiB. Both could use up the memory of the server.
- The GraphQL proxy stops at the start when `POSTGRAPHILE_RPC_URL` is not set.
  It used the address of a container that no longer exists and answered every
  request with 503.
- The localnet E2E suites expect the registration payment to stay as own stake.

### Fixed

- The localnet scripts use the current source of `xian-py` and `xian-contracting`.
  They kept an older build until the version of the package changed.
- A stopped chain raises one critical alert, `XianBlockProductionStalled`, after
  about seven minutes. It reads the height of Malachite, so it also works on a
  host with the native validator image, where no alert came before. The second
  alert, `XianSharedNetworkBlockProgressStalled`, is gone. Remove the name from
  your own alert routes.
- The GraphQL proxy accepts the index schema the node writes. It answered
  every request with 503.
- The node gets 120 seconds to load its state at the start, so a large state
  no longer makes it restart forever.
- `localnet stop` also ends validators whose supervisor was killed.
- The node image builds its packages with fixed versions of the build tools. A
  new tool version could make a second build of the same release differ.
- The localnet commands name a home they cannot open instead of printing a
  Python traceback.
- When a localnet process stops, the supervisor log names the log file of that
  process.
