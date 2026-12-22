"""Compare the whole BDS index with the committed store of its node."""

import asyncio
import json
import re
import time

from localnet_chain_checks import command
from localnet_e2e_support import E2EError

RETRY_SECONDS = 1.0
# Nonces and the block marker are the node's own records, which BDS leaves out.
STORE_SCRIPT = r"""import json, sys
from pathlib import Path
from contracting.storage.driver import Driver
from xian.services.bds.serializer import postgres_json, postgres_text
store = Driver(vm_profile="xian_vm_v2", storage_home=Path(sys.argv[1]))._store
print(json.dumps({
    postgres_text(key.decode()): postgres_json(value.decode())
    for key, value in store._require_open().items(b"")
    if not key.startswith((b"__n.", b"__n:", b"__latest_block"))
}))
"""
INDEX_QUERY = """SELECT json_build_object(
  'state', (SELECT jsonb_object_agg(key, value) FROM state),
  'system_changes', (SELECT count(*) FROM state_changes WHERE origin_type = 'system'))"""
_TIME = re.compile(r'\{"__time__": \[[^\]]*\]\}|"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d+)?"')


def _comparable(value):
    # The index holds a stored time as text or as the wire form.
    return _TIME.sub('"time"', json.dumps(value, sort_keys=True))


def stale_keys(chain, index):
    """Keys whose indexed value differs from the stored JSON of the chain."""
    known = {key: _comparable(value) for key, value in index.items() if value is not None}
    wanted = {key: _comparable(json.loads(text)) for key, text in chain.items()}
    return sorted(key for key in known.keys() | wanted if known.get(key) != wanted.get(key))


async def committed_state(runner):
    home = runner.app_home / runner.bds_node.moniker / "app/xian"
    return json.loads(await command(*runner.workload_interpreter(), "-", home, input=STORE_SCRIPT))


async def index_matches_chain(runner, query):
    """Every key, those the chain changed without a transaction included."""
    deadline = time.monotonic() + runner.args.rpc_timeout_seconds
    while True:
        chain = await committed_state(runner)
        index = await asyncio.to_thread(query, INDEX_QUERY)
        stale = stale_keys(chain, index["state"])
        if not stale:
            break
        if time.monotonic() > deadline:
            raise E2EError(f"BDS index differs from the chain at {len(stale)} keys: {stale[:10]}")
        await asyncio.sleep(RETRY_SECONDS)
    if not index["system_changes"]:
        raise E2EError("The index holds no system change, so the comparison proves too little")
    return {"keys": len(chain), "system_changes": index["system_changes"]}
