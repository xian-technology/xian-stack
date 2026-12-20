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

The Malachite qualification uses the same funded note and wallet recovery
scenario below. Build the Malachite binary and the sibling `xian-js` types and
client packages before running it. Supply the executable of an installed
`xian-wallet-cli` Python environment to exercise its `finalized_history` API
against the validating node and recover the same wallet balance.

```bash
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

## CometBFT

The core and full five-node suites require `15-native-xian-matrict` to pass.
The phase uses its own disposable native CometBFT/ABCI processes so it can
exercise two genesis profiles without patching the other integration tests.
Both profiles use five equal-power ML-DSA-65 validators, strict version-2
accounts, real native currency and paid metering. Local validating RPCs enable
transaction simulation for wallet fee review.

### Run

Use matching sibling checkouts of `xian-js`, `xian-py`, `xian-abci`,
`xian-contracting` and `xian-configs`. Install Go, Node.js/npm, uv, Python
3.14, Rust and a C compiler. The JS wallet package carries the verifier-matched
prover WASM. The first normal run builds the host Comet and validator key
executables from the stack's verified archive and compiles the sibling SDK.
The stack checks the Comet binary's release identity before starting either
network. To reuse tools from this same release, set `XIAN_COMET_TOOLS_DIR`.

To run just the five-validator phase, from `xian-stack`:

```bash
make matrict-localnet-inputs
uv sync --locked --group dev
.venv/bin/python scripts/localnet_matrict.py --output-dir .artifacts/matrict-localnet
```

The default port range is `127.0.0.1:42180–42189`. Use `--port-offset` to
run an isolated instance elsewhere. The standalone runner and the core and full
suites call the same scenario. A missing node, prover, receipt or agreement
fails the run.

### What the gate checks

The default profile processes a signed native-pool request and a retired
note-token request. Both must fail, leaving the pool absent and its balance
zero. A second fresh network opts into `local-matrict` with a new 32-byte pool
ID. A separate public sponsor approves 55 XIAN for the canonical pool, funds
49 cover wallets with one XIAN each and funds Alice with six XIAN. The wallet
constructs a payment from 100 genuinely funded notes. Alice pays Bob six XIAN.
Bob restores his encrypted backup from before he issued the invoice and
rediscovers the payment. He pays Carol two XIAN, receives four XIAN in change
and uses a fee-paying zero deposit to add a second owned input. He withdraws
three XIAN to a separate public beneficiary.

The gate independently checks the code, hash and height of each paid
transaction on all five validators. It compares their committed block ID and
next-header app hash, stored note and encrypted output bytes, serials, escrow,
public payout and sponsor balance after fees. The expected final state has
107 notes, six distinct spent serials and 52 XIAN in escrow. The beneficiary
receives exactly three XIAN. The report in `matrict-receipts.json` contains
transaction hashes, heights, submitted wire bytes, charged chi, state hashes
and public accounting totals. The harness supplies 200,000 chi per call, so
the receipt charge includes the chain’s unused-chi charge.
The gate also changes one bit of the pool ID in an otherwise identical genesis
and requires a different state root. After all five nodes confirm every receipt,
it stops one validator, exports its funded state and imports it into a fresh
store against the matching successor-header root from the four live peers.
The rebuilt state must reproduce the pool identity, note and serial counts,
escrow and complete app hash. Node homes, validator keys, passwords and wallet
backups are temporary.
