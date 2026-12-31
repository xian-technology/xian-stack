# Release Pipeline

## Coordinated Releases

The releasable repos in the Xian workspace now use tag-driven GitHub Actions workflows.
Python packages publish through PyPI Trusted Publishing, npm packages publish from
tag pushes, and `xian-stack` publishes GHCR images from an explicit manifest.

`xian-meta/release-units.json` lists every package and app with its tag, its
release workflow, the registries it publishes to and the units that must be live
first. Add a new package there. CI in `xian-meta` compares the list with the
packages and workflows of each repo, and the scripts here read it.

Print the release order for the current sources instead of copying it into a
document.

```bash
python3 scripts/release_orchestrator.py plan
```

A package can be tagged once every package it installs is live on PyPI or npm.
A pushed tag alone is not enough, because the release workflows install from
the registries. `xian-stack` is the last core release because its manifest pins
the exact commits of the others. `xian-dex-automation` and `xian-deploy`
follow the stack.

The VM wheel includes the native compiler and transaction admission code.
Changes to either select a VM release. The browser VM package
(`@xian-tech/vm`) uses a separate `vm-wasm-vX.Y.Z` release tag in
`xian-contracting`. Coordinate that tag separately from the Python release.

## Release Orchestrator

Use the local orchestrator in `xian-stack` to release changed components and
promote prereleases. `<workspace>` is the directory that holds the sibling repos.

Lockfiles, tests, docs, READMEs and CI workflows are not part of a Python
package, so a change to them alone does not plan a new version. A README change
never does. A Python package also gets a new version when the range it published
for another Xian package has to move.

### Versions and release notes

Each package has a `CHANGELOG.md`. The largest heading under `Unreleased` sets
the next version, and the entries become the text of the GitHub release. The
[changelog rules](https://github.com/xian-technology/xian-meta/blob/main/docs/REPO_CONVENTIONS.md#changelog)
list the headings. To change a planned version, change the entries.

`plan` names every package that has changes but no entry. `prepare`, `rehearse`
and `verify` refuse to continue until each planned package has one, also when it
only moves to newer Xian packages. `prepare` dates the entries of a stable
release. A prerelease leaves them under `Unreleased` and shows them in its notes.

### Plan and prepare

Use clean sibling checkouts on `main`, synchronized with their origins.
Include `xian-dex-automation` for the Stack qualification tests. Run each
phase from `xian-stack`. Use the same selection and channel flags throughout.
The default plan promotes prereleases. Use `--beta` before the
subcommand only for a beta release. Use `plan --no-fetch` for a provisional
offline inspection.

```bash
python3 scripts/release_orchestrator.py plan
python3 scripts/release_orchestrator.py prepare
```

Review the plan before running `prepare`. Preparation creates **local
commits** in provider order without pushing branches or tags. It groups
shared Python packages on a single contracting commit. It aligns the
compiler and VM package versions, Cargo and npm locks, downstream Python
locks, SDK manifests and workflow checkout revisions. It lets the linter and the
native node build the compiler and the VM of this release. It moves both limits of
every Xian version range to the planned or latest release. Runtime preparation
includes dependent lock and pin updates even in repositories without
a planned tag. DEX automation remains a qualification input only.
A failure can leave completed local commits and unfinished changes.
Inspect each checkout before continuing.

The SDK tests the published `@xian-tech/compiler` tarball. When a coordinated
release prepares a new compiler version, the SDK keeps its matching
`xian-contracting` fixture revision until npm has published that version.
Then update the exact SDK dev dependency and lockfile using
[the SDK release steps](https://github.com/xian-technology/xian-js/blob/main/docs/RELEASING.md)
and align the fixture revision. Preparation never rewrites the registry
tarball or integrity hash.

For Stack, review the final component SHAs, node lock digest and
`release/rust-inputs/<contracting-ref>/`. The two Rust wheel locks come
from that exact source revision. Verify their dependency changes and
checksums before accepting them. An inconsistent existing set blocks
preparation. Keep historical sets immutable. Validate each affected repo,
then push the reviewed commits in the printed order. Wait for CI. A change
to any provider commit requires fresh downstream pins.

### Rehearse

GitHub refuses to move a tag, so a release that fails after tagging costs a version.
Rehearse the pushed commits first:

```bash
python3 scripts/release_orchestrator.py rehearse
```

This starts the release workflow of `xian-stack`, `xian-abci` and each planned
package of `xian-contracting` on the commit to be tagged. It runs the same jobs
as the release, including all platform builds, and publishes nothing. The node
image goes to a file, and the reproducibility check compares its own build with
that file. All rehearsals run at the same time. The one for the stack takes
about as long as the release itself, which was four and a half hours for
v0.5.0.

Run the command again to see the state of each rehearsal and to restart failed
ones. A new commit needs a new rehearsal. The other repositories have none yet.
Start the browser VM package by hand, since the orchestrator does not tag it:

```bash
gh workflow run release.yml --repo xian-technology/xian-contracting \
  --ref main -f rehearse_tag=vm-wasm-vX.Y.Z
```

Before you start the stack rehearsal, freeze the repos whose commits
`xian-stack` pins, until the stack is tagged: `xian-contracting`, `xian-py`,
`xian-js`, `xian-abci`, `xian-cli`, `xian-dex-automation` and `xian-configs`. Push
nothing there. Every commit, even one line in a README, needs a new `prepare` and
with it a new stack rehearsal of several hours.

A rehearsal can't cover the uploads to PyPI, npm and GHCR, the signatures and
the GitHub release.

### Verify and publish

Rerun the plan after pushing. Confirm the units, versions, channel and
source commits against the approved release ledger. Use `--skip-unit`
to exclude tags outside the approved set. Verify before publishing.

```bash
python3 scripts/release_orchestrator.py plan
python3 scripts/release_orchestrator.py verify
```

Verification replays preparation on disposable snapshots. Pending edits,
stale locks, missing wheel inputs, moved branches, tag conflicts and
missing or failed checks stop the release. Each required repository
needs a successful validation workflow for its exact main commit, and each
package with a rehearsal needs a successful one for that commit.
Contracting also requires the determinism workflow. If checks with the same
name overlap, verification waits for all of them to finish. The most recently
started attempt determines the result, even if an earlier run finished later.

Only after publication approval, run
`python3 scripts/release_orchestrator.py apply`. This repeats verification
before creating the first tag. It then tags each unit for its verified SHA as
soon as everything the unit installs is live on PyPI and npm. Units that do not
depend on each other publish at the same time, and Stack comes last. It never
writes version edits or pushes main.

`apply` runs until every package is live, which can take a few hours. It stops
when a release workflow fails and prints the address of that run. Repair the
cause or rerun the failed jobs, then run `apply` again. It continues with the
units that have no tag yet and waits for the ones already on their way. Never
move a published tag. The Stack workflow is still testing and publishing the
node image when `apply` ends.

The `xian-js` release unit is intentionally repo-wide. Changes under
`xian-js/packages/web-kit/` are released by the `xian-js` tag workflow, which
verifies all JS package versions match the tag and publishes all five npm
packages together. If `web-kit` becomes a standalone repository later, add it to
`xian-meta/release-units.json`.
Release-process and root documentation changes in `xian-js`, such as
`.github/`, `README.md`, and `docs/`, do not create SDK package releases.
Package-facing changes under `packages/` remain release-relevant.

Before it publishes anything, every release workflow checks that the tagged
commit is on `main` and that the changelog has a section for the tag. It creates
the GitHub release from the pushed tag. A failed run can be restarted: it keeps
what is published and adds what is missing. The shared steps are described in the
[conventions](https://github.com/xian-technology/xian-meta/blob/main/docs/REPO_CONVENTIONS.md#workflows).
No separate “publish a GitHub release first” step is needed.

## Fork-Managed IntentKit Releases

`xian-intentkit` is intentionally not part of the coordinated release
orchestrator. It is an upstream IntentKit fork, and upstream keeps
`pyproject.toml` at `0.0.0` while release CI injects the GitHub Release tag into
both `pyproject.toml` and `intentkit/__init__.py` at build time. Changing that
metadata model in the fork would create avoidable merge pressure on future
upstream updates.

Release `xian-intentkit` through its repo-local GitHub Release flow when the
fork itself changes. In the Xian fork, the PyPI publish job is intentionally
skipped; GitHub Release events build the fork's GHCR images and integration
artifacts. Keep the Xian release orchestrator focused on the package and stack
repos whose workflows are tag-driven from `origin/main`.

## App Releases

`plan` also lists every app with unreleased changes, the version ranges that
are behind, and the packages that must be live first. The script never tags an
app. After the packages are published, move the apps to them:

```bash
python3 scripts/release_orchestrator.py align xian-dex xian-hub-web
```

`align` edits the version ranges and refreshes the lockfiles. Without names it
covers every app and website checkout. Selecting `xian-nft` includes the
separately published Python package in `client/`. The changes stay uncommitted. Run
the app's own checks and update its pinned checkout revisions. Set the version
that `plan` names and date the entries in the app's repo:

```bash
python3 ../xian-meta/scripts/changelog.py release X.Y.Z
```

Commit both. Push `vX.Y.Z` once the main validation is green. Follow the app's
README for generated files, such as the homepage VM in `xian-technology-web`.

`xian-bridge`, `xian-deploy` and `xian-tg-bot` publish a GitHub release without
files.

After a release of `xian-js`, `xian-wallet-browser` or `xian-wallet-app`, move
the three commits in `xian-meta/.github/workflows/cross-repo-smoke.yml` to the
released ones. The nightly wallet check tests them, and it fails while one is
older than the last release.

## Python Package Releases

Each Python release workflow:

- builds wheel and source artifacts
- verifies the built version matches the pushed tag
- publishes to PyPI through Trusted Publishing
- creates a GitHub Release and attaches the built artifacts

Trusted Publishing has to be set up once in PyPI for each project. The table below
names the GitHub environment each workflow expects.

### PyPI Trusted Publisher Setup

The PyPI-side registration is still a manual step. Use the PyPI project settings page for each package:

- existing project: `https://pypi.org/manage/project/<project-name>/settings/publishing/`
- new project: use the pending publisher flow in PyPI before the first release

The helper below prints the exact values to enter:

```bash
python3 ./scripts/trusted_publishers.py markdown
```

Current publisher matrix:

| PyPI project | GitHub owner | GitHub repo | Workflow filename | Environment |
| --- | --- | --- | --- | --- |
| `xian-tech-accounts` | `xian-technology` | `xian-contracting` | `release.yml` | `pypi-xian-accounts` |
| `xian-tech-runtime-types` | `xian-technology` | `xian-contracting` | `release.yml` | `pypi-xian-runtime-types` |
| `xian-tech-compiler-core` | `xian-technology` | `xian-contracting` | `release.yml` | `pypi-xian-compiler-core` |
| `xian-tech-vm-core` | `xian-technology` | `xian-contracting` | `release.yml` | `pypi-xian-vm-core` |
| `xian-tech-contracting` | `xian-technology` | `xian-contracting` | `release.yml` | `pypi-xian-contracting` |
| `xian-tech-py` | `xian-technology` | `xian-py` | `release.yml` | `pypi` |
| `xian-tech-abci` | `xian-technology` | `xian-abci` | `release.yml` | `pypi` |
| `xian-tech-cli` | `xian-technology` | `xian-cli` | `release.yml` | `pypi` |
| `xian-tech-linter` | `xian-technology` | `xian-linter` | `release.yml` | `pypi` |
| `xian-tech-wallet-cli` | `xian-technology` | `xian-wallet-cli` | `release.yml` | `pypi` |
| `xian-tech-nft` | `xian-technology` | `xian-nft` | `release-client.yml` | `pypi` |

Notes:

- the workflow value entered in PyPI is the workflow filename, `release.yml`
- the environment value is optional on the PyPI side, but Xian uses it intentionally and it should match exactly
- if a package name does not exist on PyPI yet, create a pending publisher for it first; that reserves nothing until the first successful publish
- if a repo or workflow file is renamed later, update the PyPI publisher entry to match or releases will fail

## npm Package Releases

`xian-js` and `xian-wallet-browser` follow the same tag-push model, but publish
to npm instead of PyPI. A `xian-js` tag publishes these npm packages together:

- `@xian-tech/types`
- `@xian-tech/client`
- `@xian-tech/dex`
- `@xian-tech/provider`
- `@xian-tech/web-kit`

Their workflows:

- build and validate the workspace from the tagged commit
- verify the package versions match the pushed tag
- publish the packed artifacts to npm
- create a GitHub Release with the built artifacts attached

## Stack Image Releases

`xian-stack` publishes the native Malachite node image to GHCR from the
committed schema 2 recipe in `release-manifest.json`.

The manifest pins:

- exact Git refs for `xian-abci`, `xian-configs`, `xian-contracting`, `xian-py`,
  and the `xian-js` wallet used in the network gate
- digest-pinned Python, Rust, and uv images
- a Debian snapshot timestamp for all release-image `apt-get update` calls
- a fixed `SOURCE_DATE_EPOCH` for deterministic wheel archives and image layers
- pinned Python build-tool versions for `pip`, `packaging`, `wheel`, and `maturin`
  (`docker/xian-node.Dockerfile` pins `setuptools`; the package builds use these
  tools and fetch no others)
- the Malachite node version and the SHA-256 of its `Cargo.lock`
- the integrated image name

The Python runtime dependency set for the node image is exported from
`xian-stack/uv.lock`, the shared resolution for ABCI, the VM and the signing SDK, into `docker/python-runtime-requirements.txt`. Regenerate
that file with:

```bash
python3 ./scripts/export_python_runtime_requirements.py
```

The Docker build uses that file with `--require-hashes` and installs external
runtime wheels offline from the staged wheelhouse. Local Xian wheels are then
installed with `--no-deps` so the final image does not depend on live resolver
decisions from PyPI.

The image workflow:

1. validates the manifest
2. validates the pinned Malachite executable with the native Rust suite,
   relay and signer-recovery tests, and `make localnet-e2e LOCALNET_E2E_SUITE=full`
3. checks out the exact pinned component refs
4. builds and publishes `ghcr.io/<owner>/xian-node-malachite`
5. signs the published images by digest through Sigstore keyless signing
6. attaches signed release assets to the GitHub Release:
   - `release-manifest.json`
   - `image-release.txt`
   - `image-release.json`
   - `xian-monitoring.tar` and `xian-monitoring.tar.sha256`
   - per-asset `.sigstore.json` bundle files
7. runs a post-publish reproducibility audit that rebuilds the release images
   per platform and compares the observed `linux/amd64` and `linux/arm64`
   digests with the digests recorded in `image-release.json`. It also rebuilds
   the monitoring archive and checks that its bytes and checksum match.

Update the manifest before tagging `xian-stack` so the published image is reproducible from explicit component refs.

### What `image-release.json` Adds

`image-release.json` is the machine-facing release summary. It records:

- the published image repository
- the top-level multi-arch digest for each image
- the per-platform image manifest digests used by the reproducibility verifier

That file is intentionally easier for automation to consume than the plain-text
`image-release.txt` summary.

### Verifying the Monitoring Bundle

Download `xian-monitoring.tar`, `xian-monitoring.tar.sha256`, and both
corresponding `.sigstore.json` files from the chosen Stack release. Set
`release_tag` to that exact tag and run the following in the download directory.

```bash
for asset in xian-monitoring.tar xian-monitoring.tar.sha256; do
  cosign verify-blob \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --certificate-identity "https://github.com/xian-technology/xian-stack/.github/workflows/release.yml@refs/tags/${release_tag}" \
    --bundle "${asset}.sigstore.json" "$asset" || exit 1
done
shasum -a 256 -c xian-monitoring.tar.sha256
```

`xian-deploy` does not install monitoring. Unpack the verified archive on the
monitoring host. To generate the same archive format for rehearsals, run
`python3 scripts/package_monitoring.py /absolute/output-directory` from the
Stack checkout.

### Verifying A Published Image

Supported operator paths:

- Linux: full verification is supported with Docker Engine or Docker Desktop,
  Buildx, Cosign, Python 3, and the sibling Xian repos checked out under one
  workspace root. This path can verify Sigstore signatures and run the local
  reproducibility rebuild for `linux/amd64` and `linux/arm64`.
- macOS: signature and release-asset verification are supported with Cosign.
  The reproducibility rebuild is supported when Docker Desktop Buildx can build
  both `linux/amd64` and `linux/arm64` images through the configured builder.
  Expect the rebuild to take longer on non-native platforms.

Download the release assets for the tag first:

- `release-manifest.json`
- `image-release.json`
- `release-manifest.json.sigstore.json`
- `image-release.json.sigstore.json`

Use Cosign against the immutable digest, not a floating tag:

```bash
cosign verify \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp 'https://github.com/xian-technology/xian-stack/.github/workflows/release.yml@refs/tags/.*' \
  ghcr.io/xian-technology/xian-node-malachite@sha256:<digest>
```

Use the signed release assets to verify the recorded manifest and digest set:

```bash
cosign verify-blob \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp 'https://github.com/xian-technology/xian-stack/.github/workflows/release.yml@refs/tags/.*' \
  --bundle release-manifest.json.sigstore.json \
  release-manifest.json

cosign verify-blob \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp 'https://github.com/xian-technology/xian-stack/.github/workflows/release.yml@refs/tags/.*' \
  --bundle image-release.json.sigstore.json \
  image-release.json
```

The release verifier is also available as a standalone helper:

```bash
python3 ./scripts/verify_release_reproducibility.py \
  --manifest ./release-manifest.json \
  --image-release ./image-release.json \
  --workspace-root /path/to/xian
```

The reproducibility audit is a hard GitHub release gate. Images are built and
published before the audit because the verifier compares against the published
platform digests, but the GitHub release is blocked unless the rebuild passes.
Keep `release-manifest.json` current before tagging: base images, the uv helper
image, the Debian snapshot timestamp, Python packaging tool versions, and the
native node version and dependency lock are release inputs.
Rust wheel transitive dependencies are release inputs too. Release jobs restore
the reviewed Cargo locks from `release/rust-inputs/<contracting-ref>/` before
safety, publication and verification. A new contracting source pin needs a new
reviewed lock set; the preparation helper refuses unknown or mismatched inputs.
See `release/rust-inputs/README.md` for preparation and provenance.

An approved network manifest can pin the published image digest and the
reviewed native release recipe. Provision those pins in the deployment
inventory before using the fresh-chain procedure.

Use normal tags such as `v0.1.0` for stable image releases and prerelease tags
such as `v0.1.0-alpha.1` while the node image line is still maturing. Tags that
contain a hyphen are published as GitHub prereleases automatically.

### Diagnose a published image without replacing it

When publication succeeded but reproducibility failed, retain the tag, signed
release metadata and all published digests. Collect layer/file evidence with
the read-only diagnostic workflow, selecting the original tag and release run:

```bash
gh workflow run release-diagnostics.yml --ref main \
  -f release_tag=v0.3.8 -f source_run_id=44711736245
```

It checks the release run's source SHA against the immutable tag, checks the
downloaded image metadata and manifest, then rebuilds integrated AMD64 using
the recorded labels and frozen source checkouts. Its pinned build engine
matches the original v0.3.8 run; check that input when diagnosing a different
build train. It restores the reviewed original Rust wheel dependency locks.
The default diagnostic mode has read-only permissions and cannot push images
or create a release.

Download `release-layer-diagnostics` from that run for config/layer comparisons,
file and nested wheel differences, and native libraries named by their content
hashes. Tar/wheel paths are inspected rather than extracted onto the host.
A successful diagnostic job means the evidence was collected; it does not
override the reproducibility gate or declare the original release verified.

### Complete verification of already published images

If the original safety and publication jobs passed, the recovery workflow can
rebuild the published images and complete the release:

```bash
gh workflow run release-diagnostics.yml --ref main \
  -f release_tag=v0.3.8 -f source_run_id=44711736245 -f finalize_release=true
```

This checks the original run's successful manifest, safety and publication jobs,
then uses its immutable tag, frozen sibling refs, recorded labels, signed
metadata and original Dockerfile. The recovery tooling restores reviewed Rust
lockfiles, rebuilds each image listed in the release manifest on both Linux
architectures, and verifies the monitoring bundle when the tag includes it.
A separate job creates the GitHub release with the original signed assets and
new verification evidence after all checks pass. The workflow has read-only
registry permissions and finalizes the release for the existing tag. The
recovery evidence records the tooling commit separately from the original
source commit.
