# Changelog

The headings set the next version, see the
[changelog rules](https://github.com/xian-technology/xian-meta/blob/main/docs/REPO_CONVENTIONS.md#changelog).
Earlier releases are on [GitHub](https://github.com/xian-technology/xian-stack/releases).

## Unreleased

### Added

- The full localnet E2E suite replays the whole chain of the Python validators
  with the native application and stops at the first block on which the two
  disagree. `LOCALNET_E2E_NATIVE_APP_BIN` names an existing `xian-replay`;
  without it the suite builds one.

### Fixed

- The localnet commands name a home they cannot open instead of printing a
  Python traceback.
- When a localnet process stops, the supervisor log names the log file of that
  process.

## 0.6.0 - 2026-12-25

### Changed

- The node image runs execution revision 23 and admission revision 11. All
  validators of a network have to switch together.
- The public GraphQL endpoint counts schema queries against its limit and
  refuses answers above 32 MiB. Both could use up the memory of the server.
- The GraphQL proxy stops at the start when `POSTGRAPHILE_RPC_URL` is not set.
  It used the address of a container that no longer exists and answered every
  request with 503.

### Fixed

- The GraphQL proxy accepts the index schema the node writes. It answered
  every request with 503.
- The node gets 120 seconds to load its state at the start, so a large state
  no longer makes it restart forever.
- `localnet stop` also ends validators whose supervisor was killed.
- The node image builds its packages with fixed versions of the build tools. A
  new tool version could make a second build of the same release differ.
