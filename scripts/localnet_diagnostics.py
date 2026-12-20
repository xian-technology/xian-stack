"""Bounded failure evidence collected before disposable localnets are removed."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from localnet_common import fetch_json


async def collect_failure_diagnostics(session, nodes, output_dir):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    async def capture(fn):
        try:
            return await fn()
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    async def node_snapshot(node):
        result = {"rpc_url": node.rpc_url}
        for method in ("status", "net_info", "validators"):
            result[method] = await capture(
                lambda: fetch_json(session, f"{node.rpc_url}/{method}", timeout=3)
            )
        return node.moniker, result

    snapshots = await asyncio.gather(*(node_snapshot(node) for node in nodes))
    path = output_dir / "nodes.json"
    path.write_text(json.dumps(dict(snapshots), indent=2) + "\n")
    return str(path)
