"""Ensure the live suite rejects incorrect results, rollback and consensus."""

import asyncio
import copy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from xian_runtime_types.decimal import ContractingDecimal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from contract_suite_cases import Case
from localnet_contract_suite import check_execution, check_state, matching_receipts
from localnet_e2e_support import E2EError


def submission(success=True, **overrides):
    execution = {"result": 7, "chi_used": 5, "events": [], "state": []}
    execution.update(overrides)
    return SimpleNamespace(
        admission="accepted",
        message=None,
        finalized=True,
        receipt=SimpleNamespace(success=success, execution=execution),
    )


def test_success_requires_exact_result_and_events():
    case = Case("test", "con_a", "call", result=7)
    check_execution(case, submission(), ["con_a"])
    for update in [
        {"result": "8"},
        {"events": [{"contract": "con_a", "event": "unexpected", "data": {}, "data_indexed": {}}]},
        {"chi_used": 0},
    ]:
        with pytest.raises(E2EError):
            check_execution(case, submission(**update), ["con_a"])


def test_exact_typed_receipt_preserves_decimal_and_integer_distinctions():
    amount = ContractingDecimal("9007199254740993.000000000000000000000000000001")
    case = Case("typed", "con_a", "call", result=[amount, 2**60])
    check_execution(case, submission(result=[amount, 2**60]), ["con_a"])
    with pytest.raises(E2EError, match="wrong result"):
        check_execution(case, submission(result=[str(amount), 2**60]), ["con_a"])


@pytest.mark.parametrize("amount", [ContractingDecimal("1.25"), {"__fixed__": "1.25"}])
def test_event_compares_raw_and_sdk_decoded_receipts(amount):
    expected = {"contract": "con_a", "event": "Paid", "data": {"amount": "1.25"}}
    case = Case("payment", "con_a", "pay", result=7, events=(expected,))
    event = {**expected, "data": {"amount": amount}, "data_indexed": {}}
    check_execution(case, submission(events=[event]), ["con_a"])


def test_failure_requires_reason_no_events_and_no_authored_writes():
    case = Case("test", "con_a", "call", error="deliberate")
    good = submission(
        False, result="deliberate failure", state=[{"key": "currency.balances:alice", "value": "9"}]
    )
    check_execution(case, good, ["con_a", "con_b"])
    for update in [
        {"result": "wrong failure"},
        {"events": [{"event": "leaked"}]},
        {"state": [{"key": "con_b.value", "value": 99}]},
    ]:
        bad = copy.deepcopy(good)
        bad.receipt.execution.update(update)
        with pytest.raises(E2EError):
            check_execution(case, bad, ["con_a", "con_b"])


def test_receipts_compare_every_validator(monkeypatch):
    import localnet_contract_suite as checks

    nodes = list(range(5))
    seen = []

    async def receipt(session, node, tx, *, success):
        seen.append(node)
        return {"tx_result": {"code": 0, "data": "different" if node == 4 else "same"}}

    monkeypatch.setattr(checks, "receipt", receipt)
    with pytest.raises(E2EError, match="receipts disagree"):
        asyncio.run(matching_receipts(SimpleNamespace(nodes=nodes), None, object(), success=True))
    assert sorted(seen) == nodes


def test_state_checks_nested_fields_on_every_validator(monkeypatch):
    import localnet_contract_suite as checks

    nodes = [SimpleNamespace(moniker=f"node-{i}") for i in range(5)]

    async def query(session, node, path):
        assert path == "/get/con_a.orders:purchase"
        return {"status": "corrupted" if node is nodes[-1] else "open"}

    monkeypatch.setattr(checks, "query", query)
    with pytest.raises(E2EError, match="node-4.*state"):
        asyncio.run(
            check_state(
                SimpleNamespace(nodes=nodes), None, {"con_a.orders:purchase/status": "open"}, "test"
            )
        )


def test_minimum_positive_charge_is_valid():
    check_execution(Case("test", "con_a", "call", result=7), submission(chi_used=1), ["con_a"])


def test_equal_receipts_return_committed_height(monkeypatch):
    import localnet_contract_suite as checks

    async def receipt(session, node, tx, *, success):
        return {"height": "42", "tx_result": {"code": 0, "data": "same"}}

    monkeypatch.setattr(checks, "receipt", receipt)
    assert (
        asyncio.run(
            matching_receipts(SimpleNamespace(nodes=list(range(5))), None, object(), success=True)
        )
        == 42
    )


def test_equal_nested_state_passes(monkeypatch):
    import localnet_contract_suite as checks

    async def query(session, node, path):
        return {"status": "open"}

    monkeypatch.setattr(checks, "query", query)
    asyncio.run(
        check_state(
            SimpleNamespace(nodes=[SimpleNamespace(moniker="node")]),
            None,
            {"con_a.orders:purchase/status": "open"},
            "test",
        )
    )


def test_phase_is_in_default_sequence():
    from localnet_e2e_phases import PHASE_SPECS

    spec = next(item for item in PHASE_SPECS if item.name == "03-contract-functionality")
    assert spec.method_name == "contract_functionality_phase" and spec.uses_session


@pytest.mark.parametrize(
    ("info", "raw", "expected"),
    [
        ("decimal", "100", ContractingDecimal("100")),
        ("decimal", "0.123456789123456789", ContractingDecimal("0.123456789123456789")),
        ("str", "100", "100"),
        ("str", "true", "true"),
        ("str", "", ""),
        ("int", "100", 100),
        ("bool", "True", True),
        ("bool", "False", False),
        ("list", '["100", 2]', ["100", 2]),
        ("list", '[{"__fixed__":"0.6"}]', [ContractingDecimal("0.6")]),
        ("dict", '{"status": "open"}', {"status": "open"}),
        ("", "", None),
    ],
)
def test_query_preserves_scalar_types(monkeypatch, info, raw, expected):
    import base64

    import localnet_contract_suite as checks

    async def rpc(session, node, method, **params):
        return {
            "response": {"code": 0, "info": info, "value": base64.b64encode(raw.encode()).decode()}
        }

    monkeypatch.setattr(checks, "rpc", rpc)
    actual = asyncio.run(checks.query(None, None, "/get/con_a.value"))
    assert type(actual) is type(expected) and actual == expected


def test_out_of_chi_rollback_must_charge_the_supplied_budget():
    case = Case("exhausted", "con_a", "call", error="out of chi", chi=250)
    with pytest.raises(E2EError, match="exhausted budget"):
        check_execution(case, submission(False, result="out of chi", chi_used=249), ["con_a"])


def test_full_contract_checks_extend_the_payment_state_once(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import AsyncMock

    import localnet_contract_suite as checks

    deployed = []
    labels = []

    async def deploy(*, name, wait_for_tx, **kwargs):
        assert wait_for_tx
        deployed.append(name)
        result = submission()
        result.tx_hash = name
        return result

    def client(wallet, node_index, session):
        assert node_index == 0
        return nullcontext(SimpleNamespace(deploy_contract=deploy))

    runner = SimpleNamespace(
        seed="seed",
        run_id="run",
        founder_wallet=object(),
        client=client,
        fund_wallets=AsyncMock(),
        nodes=[],
    )

    async def execute(runner, session, names, wallets, scenarios, expected):
        labels.extend(case.label for case in scenarios)
        if "counter" in names:
            assert expected["payment-state"] == 42
        else:
            expected["payment-state"] = 42
        return [{"success": case.error is None} for case in scenarios]

    monkeypatch.setattr(checks, "matching_receipts", AsyncMock())
    monkeypatch.setattr(checks, "execute_cases", execute)
    monkeypatch.setattr(checks, "check_state", AsyncMock())
    monkeypatch.setattr(checks, "transaction_random_checks", AsyncMock(return_value=[]))
    monkeypatch.setattr(checks, "agreement", AsyncMock())
    payment = asyncio.run(checks.contract_suite_checks(runner, None))
    assert set(payment["contracts"]) == {"ledger", "escrow", "router"}
    full = asyncio.run(checks.contract_suite_checks(runner, None, payment=payment))
    assert payment["contracts"].items() <= full["contracts"].items()
    assert sorted(deployed) == sorted(full["contracts"].values())
    assert set(full["contracts"]) == set(checks.ROLES)
    assert set(payment["deployments"]).isdisjoint(full["deployments"])
    checks.transaction_random_checks.assert_awaited_once()
    assert all(call.kwargs["success"] for call in checks.matching_receipts.await_args_list)
    assert 0 < payment["expected_failure_count"] < payment["scenario_count"]
    assert len(labels) == len(set(labels)) > 20
    runner.fund_wallets.assert_awaited_once()
