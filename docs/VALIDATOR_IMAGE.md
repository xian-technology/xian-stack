# Python-free validator image

Use this unsigned image for fresh, private qualification networks. A single
container supervises two Rust processes. `xian-malachite` runs consensus and
`xian-replay serve` owns the native application and LMDB. They communicate
over a private Unix socket. The image includes Bash and Debian utilities.
The validator needs no Python installation, source mounts, SDK, database
server, wallet or compiler service.

The signed release still uses `integrated-malachite`. Keep that deployment,
its prepared homes and its signing history separate. This package has its
own home layout. Never start a second signer with the identity of an existing
validator.

## Build and rehearse

From `xian-stack` in the sibling workspace, use Docker Buildx with a
BuildKit frontend supporting `COPY --parents` and named build contexts.

```sh
make validator-build
docker image inspect xian-validator:local --format '{{.Id}} {{.Os}}/{{.Architecture}}'
```

The build reads `xian-abci` and `xian-contracting` from disk, including
local edits. Both Cargo builds use their checked-in locks. The application
build reads the ABCI version as text and embeds the submission contract.
Neither file requires a Python interpreter at runtime. The Rust builder
and Debian runtime images are pinned by digest. No published Xian wheel,
registry image or signed release manifest is required for this build.
Record the exact image ID and revisions for each rehearsal.

For the host-driven test, also install the usual localnet dependencies,
including Python 3.14, uv, Node.js, npm and the matching sibling repos.
Keep loopback TCP ports 45200, 45203, 45206, 45209 and 45212 free.

```sh
make validator-e2e
```

The command builds the image and JavaScript wallet, checks for a Python
interpreter and shared library in the image, then starts five validators
on a dedicated Docker bridge. Standard and MatRiCT run sequentially.
Each validator uses its own private volume, read-only root and separate
peer keys. Genesis construction, signing client transactions and wallet
recovery run outside the containers. The harness verifies paid simulation
and execution, certificates, receipt agreement, voting by all five nodes,
proposer coverage, a full restart and catch-up after a forced stop.
MatRiCT also exercises a recovered wallet, withdrawal, escrow accounting
and rejection of a repeated spend. The final drill replaces one stopped
validator with a fresh non-signing replica, restores a witnessed snapshot
and checks a payment committed during its absence. Each profile prints
a JSON report.
The harness cleans up the temporary homes, volumes, containers and bridge.

## Transfer the image

Export on the build machine for a matching target architecture. On the
receiving machine, verify the expected digest through a trusted channel
before loading. The local checksum detects transfer errors. Release
authentication requires the separate signed release procedure.

```sh
# Build machine
docker image save xian-validator:local | gzip > validator.tar.gz
sha256sum validator.tar.gz > validator.sha256

# Validator machine
sha256sum -c validator.sha256
docker image load -i validator.tar.gz
docker image inspect xian-validator:local --format '{{.Id}} {{.Os}}/{{.Architecture}}'
```

## Initialize a fresh home on Linux

The following example assumes a private Linux host network and an agreed
fresh genesis. Place `node.json`, `genesis.json`, `network.key`, a dedicated
`peer-tls.key` and the node's own `validator.key` in an empty private
directory. Use a directory owned by UID and GID 10001, mode 0700, with
private files mode 0600. Keep operator accounts and founder wallets off
the validator. For dedicated offline replicas omit the validator key and
all signing settings.

Use the node's reviewed peer roster, addresses, transport pins and moniker
in `node.json`. File paths resolve relative to the configuration file.
Use the following fields for a validator with a local consensus key.

| Setting | Value |
| --- | --- |
| `genesis_path` | `genesis.json` |
| `data_dir` | `consensus` |
| `network_key` | `network.key` |
| `validator_key` | `validator.key` |
| `peer_tls.key` | `peer-tls.key` |
| `abci_addr` | `app/replay.sock` |

Bind RPC to loopback. Review the peer listeners before using host
networking. The automated test uses a bridge with fixed private container
addresses instead. Keep the entire home on persistent storage, including
the signing database next to the validator key.

```bash
image=$(docker image inspect xian-validator:local --format '{{.Id}}')
home=/var/lib/xian/malachite
root=/srv/xian/qualification
options=(--pull never --read-only --cap-drop ALL --security-opt no-new-privileges:true
         --mount "type=bind,src=$root,dst=$home")

docker run --rm --network none "${options[@]}" "$image" check-config
# Compare chain, peer identity, TLS pin, validator address and suite with the roster.
docker run --rm --network none "${options[@]}" "$image" init
docker run -d --name xian-validator --stop-timeout 30 --network host \
    "${options[@]}" "$image"
docker logs xian-validator
```

`init` creates `app/` once and refuses an existing application home.
Startup checks configuration and waits for a new application socket.
The service stops both children if either exits. Use `docker stop
xian-validator` and `docker start xian-validator` to restart the same
container. Do not initialize again. Check height progression, signing
status and a common certified checkpoint with peers before declaring
recovery complete.

## Recovery by checkpoint replay

With the source node stopped and its full history retained, export a
certified checkpoint to a new filename in the writable home.

```bash
docker run --rm --network none "${options[@]}" "$image" \
    checkpoint-export --output "$home/archive"
```

On another fresh, non-signing replica, prepare its own configuration,
network key and peer TLS key, even when the offline peer list is empty.
Repeat the configuration check and initialization above with the new
directory. Supply the original genesis, any approved patch files in
`app/config/state-patches/`, and the archive. Obtain the expected height,
block hash, application hash and archive SHA-256 independently. Leave room
for another archive-sized temporary file on the home volume.

```bash
# Reset options to mount only the new replica directory before this command.
docker run --rm --network none "${options[@]}" "$image" checkpoint-restore \
    --archive "$home/archive" --height "$HEIGHT" --block-hash "$BLOCK_HASH" \
    --app-hash "$APP_HASH" --sha256 "$ARCHIVE_SHA256"
```

Check the returned report against the trusted checkpoint. A restored
replica does not recreate signing history. Keep it separate from a validator
identity.

## Recovery from a certified snapshot

A snapshot copies retained history and the application database. Use
`init-snapshot` on a fresh replica for this path. Ordinary `init` creates
an empty database for genesis or checkpoint replay and blocks snapshot
installation.

1. Stop the donor after a committed block. Inspect its application to
   obtain height H. Keep both services stopped throughout export.
2. Let a separate archival node commit through H + 1 and stop it. Run the
   witness command there with its own home mounted. Copy just the witness
   file to the donor, then export there.
3. Transfer just the archive to a fresh replica prepared with the same
   genesis, its own peer credentials and no validator or signer settings.
   Supply any approved patches before startup. Obtain the expected archive
   digest and checkpoint values independently. Rebuild `options` for the
   correct home at each step. Use absolute container paths for artifacts.

```bash
# Stopped donor
docker run --rm --network none "${options[@]}" "$image" inspect-app

# Stopped archival witness with the signed successor
docker run --rm --network none "${options[@]}" "$image" snapshot-witness \
    --snapshot-height "$HEIGHT" --output "$home/witness"

# Stopped donor after witness transfer
docker run --rm --network none "${options[@]}" "$image" snapshot-export \
    --witness "$home/witness" --output "$home/snapshot"

# Fresh non-signing replica after archive transfer
docker run --rm --network none "${options[@]}" "$image" check-config
docker run --rm --network none "${options[@]}" "$image" init-snapshot
docker run --rm --network none "${options[@]}" "$image" snapshot-restore \
    --archive "$home/snapshot" --height "$HEIGHT" --block-hash "$BLOCK_HASH" \
    --app-hash "$APP_HASH" --sha256 "$ARCHIVE_SHA256"
docker run --rm --network none "${options[@]}" "$image" inspect-app
```

Compare the report and inspected head with the trusted values. After a
successful restore, start the replica and verify catch-up against its peers.
If interrupted, keep the replica stopped and repeat only `snapshot-restore`
with the same inputs. Conflicting existing files are never replaced. Use
a fresh replica directory if an old restore left a hard-linked database.
Allow space for the staged stores on their destination filesystems. They
must support atomic rename without replacement.
