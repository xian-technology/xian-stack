# Stack scripts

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
- `localnet-dex-bootstrap.py` accepts a deployer account or the local founder.
- `release-safety.sh` runs repository gates and the full release suite.
- `release_manifest.py` validates the pinned node and image inputs.
- `release_orchestrator.py` coordinates releases across sibling repositories,
  lists the apps that need one and moves them to the published packages.
  `release_catalog.py` reads the release units from
  `../xian-meta/release-units.json`, `release_rehearsal.py` judges the rehearsals
  of a commit, and `release_publish.py` tags the units in order and waits until
  each one is live.
- `image_release.py` records the digests of a built node image, and
  `verify_release_reproducibility.py` builds the image again and compares it.

See [release procedures](../docs/RELEASES.md) for signing and verification.
