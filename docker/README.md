# Docker

## Purpose
- This folder contains the image definitions used by the Xian runtime stack.

## Contents
- node image definitions
- PostGraphile image support
- `s6-overlay` support assets

## Notes
- Keep runtime-image changes aligned with release manifests and smoke coverage.


## Upstream CometBFT and store inspection

The release manifest pins the official CometBFT 0.40.0 source archive and the
SHA256 of the Xian ABCI socket flush patch. The patch sets the timer to 2
milliseconds. Upstream's untyped duration schedules it after 20 nanoseconds.
Both the host tools and the image builder verify the archive, verify the patch
and apply it to the same pinned tree.

Inspect the running executable with `cometbft version`. A patched build
prints `0.39.0+<upstream-commit>.xian.<full-patch-sha256>`. The upstream
tag supplies the `0.39.0` prefix. The image also carries
`/usr/local/share/xian/cometbft-provenance.json` and the labels
`org.xian.cometbft.version`, `org.xian.cometbft.source.commit` and
`org.xian.cometbft.abci-flush-patch.sha256`. For a historical manifest
without `cometbft_abci_flush_patch_sha256`, the version ends at the commit
and the source archive is built unchanged.

The separate [`node-store-inspect`](node-store-inspect/README.md) utility links
against the pinned CometBFT libraries and is tested during image construction. It
checks stopped native stores before a full-store archive is published or
restored; it does not change CometBFT consensus or database behavior. The Python
verifier additionally binds the app checkpoint and trusted signed manifest.
