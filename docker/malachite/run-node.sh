#!/bin/bash
set -euo pipefail
umask 077

# The overrides exist for the entrypoint tests.
home=${XIAN_NODE_HOME:-/var/lib/xian/malachite}
config="$home/node.json"
socket=${XIAN_NODE_SOCKET:-/run/xian/malachite.sock}
operation=${1:-}
app_pid=
node_pid=

case "$operation" in
    "" | checkpoint-restore | prune-history)
        ;;
    checkpoint-export | snapshot-witness | inspect-store)
        exec xian-malachite --config "$config" "$@"
        ;;
    snapshot-export | snapshot-restore)
        shift
        exec xian-malachite --config "$config" "$operation" --app-home "$home/app" "$@"
        ;;
    signer-keygen | signer-init | signer-serve)
        exec xian-malachite "$@"
        ;;
    *)
        echo "Unknown Malachite container command: $operation" >&2
        exit 2
        ;;
esac

# The EXIT trap invokes this function.
# shellcheck disable=SC2329
stop() {
    trap - EXIT
    trap '' INT TERM
    if [[ -n "$node_pid" ]]; then
        kill -TERM "$node_pid" 2>/dev/null || true
        wait "$node_pid" || true
    fi
    if [[ -n "$app_pid" ]]; then
        kill -TERM "$app_pid" 2>/dev/null || true
        wait "$app_pid" || true
    fi
}

trap stop EXIT
trap 'exit 0' INT TERM

xian-malachite --config "$config" check-config
install -d -m 0700 "${socket%/*}"
rm -f -- "$socket"
xian-abci --malachite-home "$home/app" --socket "$socket" &
app_pid=$!

# The application rebuilds its state root before it listens: allow 120 seconds.
for ((attempt = 0; attempt < 480; attempt++)); do
    [[ -S "$socket" ]] && break
    kill -0 "$app_pid" 2>/dev/null || break
    sleep 0.25
done
if [[ ! -S "$socket" ]]; then
    # 86: the application cannot run the next height (protocol stop).
    status=0
    kill -0 "$app_pid" 2>/dev/null || wait "$app_pid" || status=$?
    if (( status == 86 )); then
        exit 86
    fi
    echo "The Xian application did not open its Unix socket" >&2
    exit 1
fi

xian-malachite --config "$config" "$@" &
node_pid=$!
if [[ -n "$operation" ]]; then
    wait "$node_pid"
    exit 0
fi

# A closed socket ends both processes, usually within a second of each other.
# The application's failure wins (86: protocol stop), then the node's.
app_status=0
node_status=0
status=0
wait -n -p exited "$app_pid" "$node_pid" || status=$?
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
echo "The Xian application or Malachite node exited (status $status)" >&2
exit "$status"
