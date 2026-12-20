import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import localnet_pruning as pruning
from localnet_e2e_phases import SUITES, phase_names
from localnet_e2e_support import E2EError


def test_pruning_runs_only_in_full():
    assert [name for name in SUITES if "27-live-pruning" in phase_names(name)] == ["full"]


@pytest.mark.parametrize(
    "reply",
    [
        {"result": {}},
        {"error": {"code": -32000, "data": "block (5) not found"}},
        {"error": {"code": -32603, "data": "block (4) not found"}},
        {"error": {"code": -32603, "data": "database unavailable"}},
    ],
)
def test_pruned_read_requires_the_specific_missing_item(reply):
    with (
        patch.object(pruning, "fetch_json", AsyncMock(return_value=reply)),
        pytest.raises(E2EError, match="block"),
    ):
        asyncio.run(pruning.require_missing(None, "http://localhost", "block", "5", height=5))


def test_missing_block_requires_a_native_not_found_reply():
    reply = {"error": {"code": -32603, "data": "block (5) not found"}}
    with patch.object(pruning, "fetch_json", AsyncMock(return_value=reply)):
        asyncio.run(pruning.require_missing(None, "http://localhost", "block", "5", height=5))


def test_archive_rejects_a_gap_even_when_its_floor_is_one():
    async def read(_session, _node, method, *, height):
        if method == "block":
            return {"block": {"header": {"height": str(height)}}}
        return {"height": "3" if height == 2 else str(height)}

    with patch.object(pruning, "rpc", read):
        asyncio.run(pruning.check_archive(None, None, 1))
        with pytest.raises(E2EError, match="archive"):
            asyncio.run(pruning.check_archive(None, None, 3))


def test_pruning_preserves_the_full_tail():
    with (
        patch.object(pruning, "bounds", AsyncMock(return_value=(4, 4 + pruning.KEEP - 2))),
        pytest.raises(E2EError, match="window"),
    ):
        asyncio.run(pruning.wait_pruned(None, None, 3))


def test_pruning_waits_until_the_payment_is_outside_the_window():
    bounds = [(3, 3 + pruning.KEEP - 1), (4, 4 + pruning.KEEP - 1)]
    with patch.object(pruning, "bounds", AsyncMock(side_effect=bounds)):
        assert asyncio.run(pruning.wait_pruned(None, None, 3)) == 4


def test_pruning_fixture_refuses_an_unrelated_chain(tmp_path):
    genesis = tmp_path / "genesis.json"
    original = b'{"chain_id": "xian-malachite-e2e"}'
    genesis.write_bytes(original)
    with pytest.raises(E2EError, match="wrong chain"):
        pruning.short_window(tmp_path)
    assert genesis.read_bytes() == original
