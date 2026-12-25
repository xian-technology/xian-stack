"""E2EClient supplies chi like a wallet but still submits failing calls."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from localnet_common import SIMULATION_CAPACITY_ERROR, E2EClient, simulated_chi_supply
from localnet_e2e_support import E2EError
from xian_py import CHI_ESTIMATE_MARGIN, WITHDRAWAL_CHI_MARGIN
from xian_py.wallet import Wallet
from xian_py.xian_async import XianAsync


def _client() -> E2EClient:
    return E2EClient("http://node", chain_id="xian-local-1", wallet=Wallet())


def _send(client: E2EClient, call=("con_probe", "fail"), **options):
    async def run():
        try:
            return await client.send_tx(*call, {}, **options)
        finally:
            await client.close()

    return asyncio.run(run())


def test_without_chi_it_supplies_the_estimate_plus_the_margin_even_for_a_failing_call():
    client = _client()
    failing = {"estimated": 321, "simulation": {"status": 1, "chi_used": 321}}
    with (
        patch.object(XianAsync, "estimate_chi", AsyncMock(return_value=failing)) as estimate,
        patch.object(XianAsync, "send_tx", AsyncMock(return_value="sent")) as send,
    ):
        assert _send(client, nonce=7) == "sent"

    estimate.assert_awaited_once_with("con_probe", "fail", {}, nonce=7)
    assert send.await_args.kwargs["chi"] == 321 + CHI_ESTIMATE_MARGIN
    assert send.await_args.kwargs["nonce"] == 7


def test_an_explicit_budget_is_supplied_unchanged():
    client = _client()
    with (
        patch.object(XianAsync, "estimate_chi", AsyncMock()) as estimate,
        patch.object(XianAsync, "send_tx", AsyncMock(return_value="sent")) as send,
    ):
        _send(client, chi=80)

    estimate.assert_not_awaited()
    assert send.await_args.kwargs["chi"] == 80


def test_simulated_chi_supply_sizes_a_failing_payload():
    payload = {"contract": "con_probe", "function": "fail", "kwargs": {}, "sender": "a", "nonce": 3}
    simulate = AsyncMock(return_value={"status": 1, "chi_used": 40})
    with patch("localnet_common.tr.simulate_tx_async", simulate):
        supply = asyncio.run(simulated_chi_supply(None, "http://node", payload))

    assert supply == 40 + CHI_ESTIMATE_MARGIN
    assert simulate.await_args.args == ("http://node", payload)


def test_a_withdrawal_is_sized_with_the_larger_margin():
    call = {"contract": "validators", "function": "undelegate"}
    simulate = AsyncMock(return_value={"status": 0, "chi_used": 40})
    with patch("localnet_common.tr.simulate_tx_async", simulate):
        supply = asyncio.run(simulated_chi_supply(None, "http://node", call))
    assert supply == 40 + WITHDRAWAL_CHI_MARGIN

    client = _client()
    with (
        patch.object(XianAsync, "estimate_chi", AsyncMock(return_value={"estimated": 321})),
        patch.object(XianAsync, "send_tx", AsyncMock()) as send,
    ):
        _send(client, call=("validators", "undelegate"))
    assert send.await_args.kwargs["chi"] == 321 + WITHDRAWAL_CHI_MARGIN


def test_simulated_chi_supply_retries_capacity_response_before_pricing():
    busy = {"status": 1, "chi_used": 0, "result": SIMULATION_CAPACITY_ERROR}
    simulated = AsyncMock(side_effect=[busy, {"status": 0, "chi_used": 86}])
    with (
        patch("localnet_common.tr.simulate_tx_async", simulated),
        patch("localnet_common.asyncio.sleep", AsyncMock()) as pause,
    ):
        supply = asyncio.run(simulated_chi_supply(None, "http://node", {}))
    assert supply == 86 + CHI_ESTIMATE_MARGIN
    pause.assert_awaited_once()


def _supply_for_a_call_that_must_succeed(simulated):
    with (
        patch("localnet_common.tr.simulate_tx_async", simulated),
        patch("localnet_common.asyncio.sleep", AsyncMock()),
    ):
        return asyncio.run(simulated_chi_supply(None, "http://node", {}, must_succeed=True))


def test_a_call_that_must_succeed_waits_for_a_node_that_lags_behind_its_funding():
    # A lagging node simulates the transfer without the sender's money: 252 chi, not 318.
    unfunded = {"status": 1, "chi_used": 252, "result": "Not enough coins to send."}
    simulated = AsyncMock(side_effect=[unfunded, unfunded, {"status": 0, "chi_used": 318}])

    assert _supply_for_a_call_that_must_succeed(simulated) == 318 + CHI_ESTIMATE_MARGIN


def test_a_call_that_must_succeed_reports_why_its_simulation_keeps_failing():
    refused = {"status": 1, "chi_used": 252, "result": "Not enough coins to send."}

    with pytest.raises(E2EError, match="http://node: Not enough coins to send."):
        _supply_for_a_call_that_must_succeed(AsyncMock(return_value=refused))


def test_paid_fee_chi_recovers_the_used_chi_from_the_reward_split():
    from decimal import Decimal

    from localnet_common import paid_fee_chi, unused_chi_charge

    # 180 chi used at 20 chi per token, split 0.6/0.1 burn/0.1/0.2, supplied 182.
    rewards = {
        "validator_reward": {"op": "4.4"},
        "delegator_pool_reward": {"validators": "1.0"},
        "foundation_reward": {"owner": "0.9"},
        "developer_reward": {"dev": "1.8"},
    }
    used, paid_out = paid_fee_chi(rewards, Decimal(20), Decimal("0.1"))
    assert (used, paid_out) == (180, Decimal("8.1"))
    assert unused_chi_charge(182, used) == 1
    assert unused_chi_charge(180, 180) == 0
    assert unused_chi_charge(181, 182) == 0  # ran out of chi: nothing unused


def test_paid_fee_chi_refuses_a_split_that_burns_everything():
    from decimal import Decimal

    from localnet_common import paid_fee_chi

    with pytest.raises(ValueError):
        paid_fee_chi({}, Decimal(20), Decimal(1))
