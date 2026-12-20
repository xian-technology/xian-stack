#!/bin/bash
set -euo pipefail
umask 077

home=/var/lib/xian/malachite
config="$home/node.json"
socket=/run/xian/malachite.sock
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
install -d -m 0700 /run/xian
rm -f -- "$socket"
xian-abci --malachite-home "$home/app" --socket "$socket" &
app_pid=$!

for ((attempt = 0; attempt < 120; attempt++)); do
    [[ -S "$socket" ]] && break
    kill -0 "$app_pid" 2>/dev/null || break
    sleep 0.25
done
if [[ ! -S "$socket" ]]; then
    echo "The Xian application did not open its Unix socket" >&2
    exit 1
fi

xian-malachite --config "$config" "$@" &
node_pid=$!
if [[ -n "$operation" ]]; then
    wait "$node_pid"
    exit 0
fi

exit_code=0
wait -n "$app_pid" "$node_pid" || exit_code=$?
echo "The Xian application or Malachite node exited (status $exit_code)" >&2
exit "$((exit_code == 0 ? 1 : exit_code))"
