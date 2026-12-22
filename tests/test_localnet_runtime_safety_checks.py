import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

from localnet_e2e_support import E2EError
from localnet_runtime_safety_checks import failed_execution


def result(*, success=False, finalized=True, chi=12, message="denied"):
    return SimpleNamespace(
        finalized=finalized,
        receipt=SimpleNamespace(success=success, execution={"chi_used": chi, "result": message}),
    )


@pytest.mark.parametrize(
    "submission",
    [result(success=True), result(finalized=False), result(chi=0)],
)
def test_failure_oracle_requires_committed_failure_and_charged_work(submission):
    with pytest.raises(E2EError):
        failed_execution(submission, "guard")


def test_failure_oracle_rejects_wrong_failure_reason_and_undercharged_exhaustion():
    with pytest.raises(E2EError, match="reason"):
        failed_execution(result(), "guard", fragment="out of chi")
    with pytest.raises(E2EError, match="budget"):
        failed_execution(result(message="out of chi"), "budget", budget=5000)
    actual = failed_execution(
        result(chi=5000, message="out of chi"), "budget", fragment="out of chi", budget=5000
    )
    assert actual["chi_used"] == 5000


@pytest.mark.parametrize(
    "source_name",
    [
        "CHILD_SOURCE",
        "FACTORY_SOURCE",
        "METADATA_SOURCE",
        "METER_SOURCE",
        "STORAGE_SOURCE",
        "REGISTRAR_SOURCE",
    ],
)
def test_live_fixture_sources_compile_with_canonical_compiler(source_name):
    import localnet_runtime_safety_checks as checks
    from contracting.compilation.artifacts import compile_contract_source

    compiled = compile_contract_source(
        module_name="con_runtime_fixture", source=getattr(checks, source_name)
    )
    assert compiled["vm_ir_json"]


def test_uniform_state_rejects_divergence_on_any_validator(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    import localnet_runtime_safety_checks as checks

    runner = SimpleNamespace(
        nodes=[SimpleNamespace(moniker="node-0"), SimpleNamespace(moniker="node-1")]
    )
    monkeypatch.setattr(checks, "query", AsyncMock(side_effect=["original", "changed"]))
    with pytest.raises(E2EError, match="node-1"):
        asyncio.run(checks.uniform_state(runner, object(), {"con_child.__owner__": "original"}))


def test_minimal_charged_failure_and_success_are_distinct():
    from localnet_runtime_safety_checks import successful

    assert failed_execution(result(chi=1), "one unit")["chi_used"] == 1
    with pytest.raises(E2EError):
        successful(result(), "failed transaction")
    with pytest.raises(E2EError):
        successful(result(success=True, finalized=False), "uncommitted transaction")
    assert successful(result(success=True), "success")["chi_used"] == 12


@pytest.mark.parametrize(
    "message, accepted_reason",
    [
        ("TransactionException: Transaction chi_supplied must be greater than zero", True),
        ("TransactionException: Payload key 'chi_supplied' is missing", True),
        ("TransactionException: Wrong nonce", False),
    ],
)
def test_zero_chi_probe_accepts_backend_diagnostics_and_reuses_nonce(
    monkeypatch, message, accepted_reason
):
    import asyncio
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    import localnet_runtime_safety_checks as checks

    valid = result(success=True)
    valid.tx_hash = "recovery"
    client = SimpleNamespace(send_tx=AsyncMock(return_value=valid))

    @asynccontextmanager
    async def connected(*args):
        yield client

    runner = SimpleNamespace(
        seed="zero-budget-test",
        run_id="run",
        network={"chain_id": "local-test"},
        founder_wallet=SimpleNamespace(public_key="a" * 64),
        fund_wallets=AsyncMock(),
        client=connected,
        nodes=[SimpleNamespace(moniker=f"node-{i}") for i in range(5)],
    )
    broadcast = AsyncMock(return_value={"code": 1, "log": message})
    monkeypatch.setattr(checks, "broadcast", broadcast)
    monkeypatch.setattr(checks, "agreement", AsyncMock())
    monkeypatch.setattr(checks, "uniform_state", AsyncMock())
    if not accepted_reason:
        with pytest.raises(E2EError, match="wrong reason"):
            asyncio.run(checks.zero_chi_check(runner, object()))
        client.send_tx.assert_not_awaited()
        return
    output = asyncio.run(checks.zero_chi_check(runner, object()))
    assert len(output["rejected"]) == broadcast.await_count == 5
    for call in broadcast.await_args_list:
        assert call.kwargs["accepted"] is False
    client.send_tx.assert_awaited_once()
    assert client.send_tx.await_args.kwargs["nonce"] == 0
    assert client.send_tx.await_args.kwargs["chi"] > 0
    assert output["recovery_tx"] == "recovery"


@pytest.fixture
def jail_network(monkeypatch):
    """A validator set that follows the approved votes, with one fault per test."""
    import localnet_runtime_safety_checks as checks

    members = {f"key-{i}" for i in range(5)}
    network = SimpleNamespace(active=set(members), jailed=set(), votes=[], fault=None)
    runner = SimpleNamespace(nodes=[SimpleNamespace(moniker=f"node-{i}") for i in range(5)])

    async def approve(proposer, voters, *, type_of_vote, arg, label_prefix):
        network.votes.append(type_of_vote)
        if type_of_vote == network.fault:
            return
        if type_of_vote == "jail_member":
            network.active.discard(arg["member"])
            network.jailed.add(arg["member"])
        elif type_of_vote == "unjail_member":
            network.jailed.discard(arg)
        else:
            network.active.add(arg)

    async def rpc(session, node, method):
        assert method == "validators"
        return {"validators": [{"address": key} for key in sorted(network.active)]}

    async def height(session, node):
        return 7

    async def wait_height(session, node, target):
        assert target == 10  # a validator update takes effect two blocks later

    async def uniform_state(runner, session, expected):
        for key, value in expected.items():
            checks.require((key.split(":")[1] in network.jailed) == value, f"state {key}")

    async def agreement(session, nodes, window):
        return {}

    runner.approve_members_vote = approve
    for function in (rpc, height, wait_height, uniform_state, agreement):
        monkeypatch.setattr(checks, function.__name__, function)
    network.check = lambda: checks.jail_cycle_check(runner, object(), "proposer", [], "key-3")
    return network


def test_jailed_validator_returns_only_after_a_second_decision(jail_network):
    import asyncio

    assert asyncio.run(jail_network.check()) == {"validator_counts": [4, 4, 5]}
    assert jail_network.votes == ["jail_member", "unjail_member", "add_member"]


@pytest.mark.parametrize("fault", ["jail_member", "unjail_member", "add_member"])
def test_jail_cycle_reports_a_decision_without_effect(jail_network, fault):
    import asyncio

    jail_network.fault = fault
    with pytest.raises(E2EError):
        asyncio.run(jail_network.check())
    assert jail_network.votes[-1] == fault
