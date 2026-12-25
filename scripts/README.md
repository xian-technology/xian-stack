# Scripts

## Purpose

The scripts behind the `Makefile`, the CLI and the release workflows.

## Contents

`backend.py` accepts native localnet operations, DEX setup and the
`localnet-e2e` suite as
command-line arguments or a structured `--request-json -` request from `xian-cli`.

- `malachite_localnet_init.py` creates a fresh genesis and private node homes.
- `validator_rehearsal.py` and `validator_network.py` qualify the Python-free
  image on disposable Docker networks. See [validator packaging](../docs/VALIDATOR_IMAGE.md).
- `malachite_localnet.py` and `malachite_localnet_supervisor.py` manage local
  processes. `native_intentkit.py` manages the optional sidecar.
- `localnet-e2e.py` runs the five-validator suites. Export only sanitized
  results with `export_localnet_public_proof.py`.
- `localnet_*.py` are the phases, checks and helpers of those suites;
  `localnet_e2e_phases.py` lists the phases.
- `localnet-workload.py` runs the [workloads](../workloads/README.md).
- `intentkit-x402-localnet-smoke.py` tests payments by IntentKit on a localnet.
- `prepare-matrict-localnet.sh` prepares the private-payment localnet.
- `rehearse-graphql.py` rehearses the [public GraphQL image](../docker/README.md#public-graphql).
- `localnet-dex-bootstrap.py` accepts a deployer account or the local founder.
- `validate-stack.sh` runs the repository checks, and `test-monitoring-rules.sh` tests
  the alert rules.
- `release-safety.sh` runs repository gates and the full release suite.
- `release_manifest.py` validates the pinned node and image inputs.
- `release_orchestrator.py` coordinates releases across sibling repositories,
  lists the apps that need one and moves them to the published packages.
  `release_catalog.py` reads the release units from
  `../xian-meta/release-units.json`, `release_changelog.py` takes versions and notes
  from each `CHANGELOG.md`, `release_rehearsal.py` judges the rehearsals
  of a commit, and `release_publish.py` tags the units in order and waits until
  each one is live.
- `release_protocols.py` checks that a build implements exactly the released
  protocols. `release_rust_inputs.py` restores the reviewed
  [Rust lockfiles](../release/rust-inputs/README.md).
- `image_release.py` records the digests of a built node image, and
  `verify_release_reproducibility.py` builds the image again and compares it.

## Notes

See [release procedures](../docs/RELEASES.md) for signing and verification.
