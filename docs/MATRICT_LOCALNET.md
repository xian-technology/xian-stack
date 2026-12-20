# Native XIAN private-payment localnet

## Malachite

Use the `matrict` genesis profile to enable native private XIAN on a fresh
Malachite network. This profile uses strict version-2 accounts, paid metering,
ML-DSA-65 validator keys and independent Ed25519 networking keys. The ordinary
genesis profile starts with the pool off. Genesis binds the pool identity, and
the node's existing native VM verifies the proofs produced by the wallet's
matching WASM artifact.

```bash
xian network localnet init --home ./private-dev --genesis-profile matrict
xian network localnet start --home ./private-dev
```

Initialization reports `founder_account_file`, an owner-only SDK master-account
JSON file for the funded development account. Keep the whole home private.
It also contains every validator seed and operator credential.

The Malachite qualification uses the funded note and wallet recovery
scenario below. Build the Malachite binary and the sibling `xian-js` types and
client packages before running it. Supply the executable of an installed
`xian-wallet-cli` Python environment to exercise its `finalized_history` API
against the validating node and recover the same wallet balance.

```bash
make matrict-localnet-inputs
uv run --locked python scripts/localnet_malachite_matrict.py \
  --home /tmp/xian-matrict-proof \
  --wallet-cli-python ../xian-wallet-cli/.venv/bin/python
```

After restarting the five validators, the sponsor signs the first payment
record with its next nonce. This passes admission and tests the pool's
persisted spent serials. All five receipts must report `Note already spent.`
The sponsor pays the failed call's fee. Private history, escrow and the
beneficiary balance must remain unchanged.

The report includes the genesis commitment, the withdrawal's
`restart_checkpoint`, all receipts and the `final_state` after the rejected
spend. The runner stops the validators on exit and keeps logs and wallet
backups in the private chain home.

## What the gate checks

The core and full suites run `15-native-xian-matrict`. They check that the
standard network has no active privacy pool, stop those nodes and start five
validators using the `matrict` genesis profile. They restart the standard
network after verifying the private scenario.

A sponsor approves 55 XIAN for the pool. Alice and 49 cover wallets fund
100 notes. Alice sends Bob six XIAN. Bob recovers the payment from his
pre-invoice backup, sends Carol two XIAN, receives four XIAN in change and
uses a zero deposit to obtain a second input. He withdraws three XIAN for
a public beneficiary. The validators must agree on every receipt, the
committed block ID, the successor header’s application hash, and the final
state of the pool, including 107 notes, six spent serials and 52 XIAN in
escrow.

The gate also changes one bit of the pool ID in an otherwise identical genesis
and requires a different state root. The standalone command prints its JSON
report to stdout. Only share the sanitized proof produced by the E2E exporter.
