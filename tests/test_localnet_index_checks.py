import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import localnet_index_checks as checks
from localnet_e2e_support import E2EError


def test_comparison_names_missing_stale_and_extra_keys():
    chain = {"a": "1", "b": '{"x": 1, "y": 2}', "c": "3", "time": '{"__time__": [2026, 1, 2]}'}
    index = {
        "b": {"y": 2, "x": 1},
        "c": 2,
        "d": 4,
        "gone": None,
        "time": "2026-01-02 00:00:00",
    }
    assert checks.stale_keys(chain, index) == ["a", "c", "d"]
    assert checks.stale_keys({"a": '"1"'}, {"a": 1}) == ["a"]


def compare(monkeypatch, chain, indexes):
    monkeypatch.setattr(checks, "committed_state", AsyncMock(return_value=chain))
    monkeypatch.setattr(checks, "RETRY_SECONDS", 0)
    runner = SimpleNamespace(args=SimpleNamespace(rpc_timeout_seconds=0.2))
    return checks.index_matches_chain(runner, Mock(side_effect=indexes))


def rows(state, system):
    return {"state": state, "system_changes": system}


def test_index_may_lag_but_must_reach_the_chain(monkeypatch):
    comparison = compare(monkeypatch, {"a": "2"}, [rows({"a": 1}, 1), rows({"a": 2}, 1)])
    assert asyncio.run(comparison) == {"keys": 1, "system_changes": 1}


def test_a_key_that_stays_stale_fails(monkeypatch):
    comparison = compare(monkeypatch, {"a": "2"}, iter(lambda: rows({"a": 1}, 1), None))
    with pytest.raises(E2EError, match="'a'"):
        asyncio.run(comparison)


def test_a_run_without_system_changes_proves_nothing(monkeypatch):
    comparison = compare(monkeypatch, {"a": "2"}, [rows({"a": 2}, 0)])
    with pytest.raises(E2EError, match="system change"):
        asyncio.run(comparison)
