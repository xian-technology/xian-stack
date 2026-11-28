# Paid account and validator benchmarks

Run from the matching sibling checkouts. Use Go 1.25 or later, Python 3.14,
`uv`, `bash`, `sha256sum`, `patch` and `tar` on the host. The builder fetches the
CometBFT archive named in the release manifest and verifies its SHA256 before
compiling the node and validator key tool. It also verifies and applies the
2 ms ABCI socket flush patch specified in the release manifest. The benchmark
requires the exact upstream commit and patch identity and records the binary
SHA256. Historical stock manifests require the upstream commit alone. Use
`scripts/build_comet_tools.py --manifest PATH --output DIR` for a specific
release.

```sh
uv sync --locked --group dev
python3 scripts/build_comet_tools.py
export PATH="$PWD/.artifacts/comet-bin:$PATH"
.venv/bin/python scripts/account_benchmark.py --cometbft "$(command -v cometbft)" \
  --accounts hybrid --validators ml_dsa_65 --operations 1200 --wallets 32 \
  --rate 100 --output .artifacts/pq-strict-100
```

Each run creates a new private directory and four loopback validator homes.
It starts the real ABCI and Comet processes, funds independent senders from
the local founder, and signs a finite corpus before timing the network.
Every transfer sends one XIAN to the same recipient and pays the chain fee.
The strict profile provisions hybrid records for the founder, validator
operators and senders, disables the legacy proof feature, and requires
compact hybrid spends and ML-DSA-65 votes. Keys in the home directories
are disposable test credentials. Share `report.json` alone.

Run the stock node's synced environment with the same script, Comet binary
and inputs when the manifests agree on the consensus build. To compare
releases with different Comet identities, supply each arm's matching binary.
Pass `--workspace /path/to/stock/siblings`,
`--accounts legacy --validators ed25519`. Use a clean checkout of each
component. On the candidate, `--accounts legacy --validators ml_dsa_65`
measures the validator change on a legacy transfer workload.
`--accounts hybrid --validators ed25519` measures the v1 migration wire format.
Use a distinct output directory for each run. The harness uses a 500 ms commit timeout and a 1 s proposal timeout. Set `--propose-timeout-ms 2000` in both arms to measure the current localnet proposal timeout. The optional
`--check-migration` on the candidate's legacy workload enrolls a separately
funded account, verifies the registered record across validators, confirms an
old-key spend is rejected and commits a spend with the new signer before
starting the load clock.

The report counts exact submitted hashes with successful block results.
It verifies the recipient balance, the committed block and its subsequent
app hash on every node. It records the actual commit signature size and
requires distinct commit votes exceeding two thirds of this equal-power set.
End-to-end TPS divides this successful count by time from first scheduled
dispatch through observation of the last receipt. Latencies start when each
transaction is submitted. The `blocks` observations expose warm-up, backlog
and drain, and `submission_span_s` shows when the client missed its offered
rate. `mean_block_tx_bytes` measures the exact transaction bytes in a block.
`mean_json_bytes` measures the SDK's JSON representation, including its
hex-encoded authorization. Signing duration includes payload validation
and serialization. Wallet generation and genesis provisioning are outside
both the signing and network clocks. The report includes signer CPU time, total node lifecycle CPU seconds and the one-minute host load observed at each block.

For capacity comparisons, run multiple offered rates and repeat each sample
on idle, identical hardware, alternating the order. Enable
`XIAN_PERF_ENABLED=1` in both arms to capture per-node ABCI stage timings in
`node-i/xian-perf.json`. Preserve the revision set, native wheel build,
Comet configuration, host CPU, background load and block results with the
measurement. A short cohosted run measures that workload. A sustained TPS
claim also requires stable queues and tail latency over multiple longer
windows, then independent validators under representative WAN conditions.

For a Compose localnet with ML-DSA-65 validators, put the host key tool on
`PATH` and run `make localnet-init LOCALNET_VALIDATOR_KEY_TYPE=ml_dsa_65`.
This creates a new localnet and its operator spending keys. The account
policy is configured independently in genesis. Use the benchmark strict
profile to exercise the combined policy.
