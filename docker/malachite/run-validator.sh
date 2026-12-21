#!/bin/bash
set -euo pipefail
umask 077

home=${XIAN_VALIDATOR_HOME:-/var/lib/xian/malachite}
config="$home/node.json"
app="$home/app"
operation=${1:-}

case "$operation" in
    init | init-snapshot | inspect-app)
        if (( $# != 1 )); then
            echo "$operation takes no arguments" >&2
            exit 2
        fi
        if [[ "$operation" == inspect-app ]]; then
            exec xian-replay --inspect-malachite-lmdb "$app/xian/lmdb"
        fi
        exec xian-replay "$operation" "$home/genesis.json" "$app"
        ;;
    keygen | peer-keygen | signer-keygen | signer-init | signer-serve)
        exec xian-malachite "$@"
        ;;
    check-config | inspect-store | checkpoint-export | snapshot-witness)
        exec xian-malachite --config "$config" "$@"
        ;;
    snapshot-export | snapshot-restore)
        shift
        # Check the native genesis pin without opening or creating a store.
        xian-replay check-home "$app"
        exec xian-malachite --config "$config" "$operation" \
            --app-home "$app" --app-bin xian-replay "$@"
        ;;
    checkpoint-restore)
        # Verification needs a private temporary copy even with a read-only root.
        export TMPDIR="$home"
        ;;
    "" | prune-history)
        ;;
    *)
        echo "Unsupported native validator command: $1" >&2
        exit 2
        ;;
esac

# Keep stdout reserved for the requested command's JSON response.
xian-malachite --config "$config" check-config >/dev/null

# Stop consensus before the application so it can finish pending work.
# shellcheck disable=SC2329
stop() {
    trap '' TERM INT
    local pid
    for pid in "${node_pid:-}" "${app_pid:-}"; do
        [[ -n "$pid" ]] || continue
        kill -TERM "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    done
}
trap stop EXIT
trap 'exit 0' TERM INT

# Only the application may replace a stale socket after locking its store.
# On restart, wait for a replacement before letting consensus open its store.
socket="$app/replay.sock"
previous=
if [[ -S "$socket" ]]; then
    previous=$(stat "$socket")
fi
xian-replay serve "$app" &
app_pid=$!
until [[ -S "$socket" && "$(stat "$socket" 2>/dev/null)" != "$previous" ]]; do
    if ! kill -0 "$app_pid" 2>/dev/null; then
        # set -e exits with a failed application's status (86: protocol stop).
        wait "$app_pid"
        exit 1
    fi
    if (( SECONDS >= 120 )); then
        echo "Timed out waiting for $socket" >&2
        exit 1
    fi
    sleep 0.1
done

xian-malachite --config "$config" "$@" &
node_pid=$!
if (( $# )); then
    # The application can disconnect before the command reports its result.
    wait "$node_pid"
    exit 0
fi

# A closed socket ends both processes, usually within a second of each other:
# consensus can close its socket before reporting a startup failure, and the
# application closes its socket before it exits. Give the other process up to
# one second before the EXIT trap stops it. The application's failure wins
# (86: protocol stop), then the node's.
app_status=0
node_status=0
status=0
wait -n -p exited || status=$?
if [[ "$exited" == "$app_pid" ]]; then
    app_status=$status
    other=$node_pid
else
    node_status=$status
    other=$app_pid
fi
if (( app_status == 0 )); then
    for ((attempt = 0; attempt < 10; attempt++)); do
        kill -0 "$other" 2>/dev/null || break
        sleep 0.1
    done
    if ! kill -0 "$other" 2>/dev/null; then
        status=0
        wait "$other" || status=$?
        if [[ "$other" == "$app_pid" ]]; then app_status=$status; else node_status=$status; fi
    fi
fi
status=$((app_status ? app_status : node_status ? node_status : 1))
echo "Unexpected validator process exit (status $status)" >&2
exit "$status"
