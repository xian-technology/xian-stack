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

The host tools and node image build stock CometBFT 0.40.0 from the official
source archive pinned by commit and SHA-256 in the release manifest.

Inspect the running executable with `cometbft version`. The stock build reports
`0.39.0+<upstream-commit>` because the upstream source supplies the `0.39.0`
prefix. The image also carries `/usr/local/share/xian/cometbft-provenance.json`
and the labels `org.xian.cometbft.version` and `org.xian.cometbft.source.commit`.
An explicitly pinned `cometbft_abci_flush_patch_sha256` can reproduce a
historical build. Its version adds `.xian.<full-patch-sha256>` and the image
records the digest in `org.xian.cometbft.abci-flush-patch.sha256`.

The separate [`node-store-inspect`](node-store-inspect/README.md) utility links
against the pinned CometBFT libraries and is tested during image construction. It
checks stopped native stores before a full-store archive is published or
restored; it does not change CometBFT consensus or database behavior. The Python
verifier additionally binds the app checkpoint and trusted signed manifest.
