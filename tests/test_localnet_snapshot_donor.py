"""A stopped replica may still have a decision in its recovery journal."""

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import localnet_malachite_recovery as recovery


def test_snapshot_donor_finishes_recovery_without_accepting_more_blocks(tmp_path, monkeypatch):
    donor = recovery.Observer(tmp_path, tmp_path / "donor.sock", 8080, "donor")
    peers = {"peers": ["validator"], "mempool_peers": ["relay"]}
    settings = {"data_dir": "chain", "network_key": "identity"}
    donor.config.write_text(json.dumps({**settings, **peers}))
    monkeypatch.setattr(recovery, "make_observer", AsyncMock(return_value=donor))
    starts = []

    async def follow(runner, session, observer, target):
        starts.append((json.loads(observer.config.read_text()), target))
        return {"height": 97}

    monkeypatch.setattr(recovery, "follow_observer", follow)
    ready = asyncio.run(recovery.prepare_snapshot_donor(None, None, 93))
    assert ready == donor
    assert starts == [
        ({**settings, **peers}, 93),
        ({**settings, "peers": [], "mempool_peers": []}, 97),
    ]
