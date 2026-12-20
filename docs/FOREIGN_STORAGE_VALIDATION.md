# Dynamic foreign storage validation

## Runtime behavior

`ForeignHash` and `ForeignVariable` can be constructed inside functions using
`foreign_contract` and `foreign_name` keyword arguments. A native reference
contains its target and kind, with no writable binding or value cache.

Hash indexing, prefix `.all()` scans and variable `.get()` calls use the host
storage API and existing operation/byte charges. Each read sees current
transaction state; aliases keep their target. Targets must be single ASCII
identifiers, preventing composed keys from escaping the selected namespace.
Missing values return `None`. Writes and mutating methods are rejected, and
references cannot be serialized across the Python host boundary.

Implementation lives in `xian-contracting/packages/xian-vm-core/src/foreign_storage.rs`,
with interpreter dispatch and a dedicated VM value type. The compiler IR and
static storage paths are unchanged.

## Validation

Run `make localnet-e2e LOCALNET_E2E_SUITE=full` from `xian-stack`.
The storage scan phase deploys a data contract and a reader. It compares
ordered scan results after cross-contract writes and checks that every
validator agrees on the committed state.
