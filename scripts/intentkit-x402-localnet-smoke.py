#!/usr/bin/env python3
"""Exercise IntentKit's Xian-native x402 buyer path against a live localnet."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import secrets
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from aiohttp import web
from localnet_e2e_support import (
    INTENTKIT_OPENING_AMOUNT,
    normalize_value,
    require_successful_execution,
)
from xian_py import (
    XianAsync,
    XianClientConfig,
    XianX402PaymentPayload,
    XianX402PaymentRequirement,
    encode_json_header,
)
from xian_py.account import AccountWallet
from xian_py.account_master import account_backup_from_master
from xian_py.hybrid import HybridWallet
from xian_py.x402 import (
    PAYMENT_RESPONSE_HEADER,
    PAYMENT_SIGNATURE_HEADER,
    XianX402Facilitator,
    xian_network_id,
)

REQUIRED_CONFIG_FIELDS = (
    "rpc_url",
    "chain_id",
    "settlement_contract",
    "founder_account_file",
    "run_id",
)


def normalize_submission(submission: Any) -> dict[str, Any] | None:
    if submission is None:
        return None
    finalized = getattr(submission, "finalized", None)
    receipt = getattr(submission, "receipt", None) if finalized else None
    execution = getattr(receipt, "execution", None) if receipt is not None else None
    events = []
    if isinstance(execution, dict):
        events = execution.get("events") or []
    return normalize_value(
        {
            "submitted": getattr(submission, "submitted", None),
            "admission": getattr(submission, "admission", "unknown"),
            "finalized": finalized,
            "success": getattr(receipt, "success", None) if receipt is not None else None,
            "message": getattr(receipt, "message", None)
            if receipt is not None
            else getattr(submission, "message", None),
            "tx_hash": getattr(submission, "tx_hash", None),
            "nonce": getattr(submission, "nonce", None),
            "events": events,
        }
    )


class X402SellerService:
    def __init__(
        self,
        *,
        rpc_url: str,
        chain_id: str,
        requirement: XianX402PaymentRequirement,
        facilitator: HybridWallet,
        settlement_chi: int,
    ) -> None:
        self.rpc_url = rpc_url
        self.chain_id = chain_id
        self.requirement = requirement
        self.facilitator = facilitator
        self.settlement_chi = settlement_chi
        self.payment_payload: XianX402PaymentPayload | None = None
        self.settlement_submission: Any | None = None
        self.request_count = 0

    async def handle_paid_resource(self, request: web.Request) -> web.Response:
        self.request_count += 1
        payment_header = request.headers.get(PAYMENT_SIGNATURE_HEADER)
        if payment_header is None:
            return web.json_response(
                {"error": "payment required"},
                status=402,
                headers={
                    "PAYMENT-REQUIRED": self.requirement.to_payment_required_header(),
                },
            )

        payload = XianX402PaymentPayload.from_header(payment_header)
        async with XianAsync(
            node_url=self.rpc_url,
            chain_id=self.chain_id,
            wallet=self.facilitator,
            config=XianClientConfig(vm_profile="xian_vm_v2"),
        ) as client:
            facilitator_api = XianX402Facilitator(
                client=client,
                requirement=self.requirement,
            )
            settlement = await facilitator_api.settle(
                payload,
                mode="checktx",
                wait_for_tx=True,
                chi=self.settlement_chi,
            )

        if not settlement.success or settlement.submission is None:
            return web.json_response(
                {"error": str(settlement.error or "settlement failed")},
                status=500,
            )

        self.payment_payload = payload
        self.settlement_submission = settlement.submission
        return web.Response(
            text="intentkit paid content",
            headers={
                PAYMENT_RESPONSE_HEADER: encode_json_header(
                    {
                        "success": True,
                        "network": payload.network,
                        "asset": payload.asset,
                        "amount": payload.amount,
                        "amountText": payload.amount,
                        "paymentId": payload.payment_id,
                        "payer": payload.payer,
                        "payTo": payload.pay_to,
                        "transaction": settlement.submission.tx_hash,
                    }
                )
            },
        )


async def prepare_buyer(args, agent, founder, seller):
    from intentkit.core.agent.wallet import process_agent_wallet
    from intentkit.wallets import get_wallet_provider

    stored = await process_agent_wallet(agent, old_wallet_provider="none")
    if not stored.xian_wallet_data.startswith("enc:v1:"):
        raise RuntimeError("IntentKit did not encrypt the new wallet")
    provider = await get_wallet_provider(agent)
    if provider.address != stored.xian_wallet_address or not isinstance(
        provider.wallet, HybridWallet
    ):
        raise RuntimeError("IntentKit did not restore its strict account")
    async with XianAsync(args.rpc_url, chain_id=args.chain_id, wallet=founder) as client:
        deployed = await client.submit_contract(
            name=args.settlement_contract,
            code=Path(args.contract_source).read_text(),
            mode="commit",
        )
        require_successful_execution(deployed, "deploy x402 settlement")
        funding = await client.send(100, provider.address, wait_for_tx=True)
        require_successful_execution(funding, "fund IntentKit buyer")
    if await provider.get_balance() != 100:
        raise RuntimeError("IntentKit wallet did not receive its funding")
    opening = await provider.transfer(
        token="currency",
        to_address=seller,
        amount=INTENTKIT_OPENING_AMOUNT,
        stamps=2000,
        wait_for_tx=True,
    )
    require_successful_execution(opening, "open IntentKit account")
    if str(await provider.get_balance(address=seller)) != str(INTENTKIT_OPENING_AMOUNT):
        raise RuntimeError("IntentKit transfer did not credit the seller")
    return provider.address, normalize_submission(opening), str(await provider.get_balance())


async def run_smoke(args: argparse.Namespace) -> dict[str, Any]:
    os.environ.setdefault("REDIS_HOST", "localhost")
    os.environ["ENCRYPTION_KEYS"] = "test:" + base64.b64encode(secrets.token_bytes(32)).decode()
    os.environ["XIAN_LOCALNET_CHAIN_ID"] = args.chain_id
    os.environ["XIAN_LOCALNET_RPC_URL"] = args.rpc_url

    from intentkit.models.agent_data import AgentData
    from intentkit.models.x402_order import X402Order
    from intentkit.tools.base import IntentKitTool
    from intentkit.tools.x402.pay import X402Pay

    # Only storage and agent context are local fixtures. Reload the persisted wallet
    # for the opening, the payment and the order, as separate tool calls would.
    row = {"xian_wallet_address": None}

    async def read_agent(agent_id):
        assert agent_id == args.agent_id
        return SimpleNamespace(**row)

    async def store_agent(agent_id, values):
        row.update(values)
        return await read_agent(agent_id)

    master = json.loads(Path(args.founder_account_file).read_bytes())
    facilitator = HybridWallet(account_backup_from_master(master, "active"))
    seller = AccountWallet.generate()
    resource_path = f"/x402/{args.run_id}/data"
    service_ref: dict[str, X402SellerService] = {}

    async def handle_paid_resource(request: web.Request) -> web.Response:
        return await service_ref["service"].handle_paid_resource(request)

    app = web.Application()
    app.router.add_get(resource_path, handle_paid_resource)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", args.seller_port)

    created_orders: list[Any] = []

    async def capture_order(order: Any) -> Any:
        created_orders.append(order)
        return SimpleNamespace(
            **order.model_dump(),
            id="intentkit-x402-localnet-order",
            created_at=datetime.now(UTC),
        )

    context = SimpleNamespace(
        agent=SimpleNamespace(
            id=args.agent_id,
            wallet_provider="xian",
            network_id="xian-localnet",
            weekly_spending_limit=None,
        ),
        agent_id=args.agent_id,
        chat_id=args.chat_id,
        user_id=args.user_id,
    )
    skill = X402Pay()

    try:
        await site.start()
        sockets = getattr(site._server, "sockets", None)
        if not sockets:
            raise RuntimeError("Could not determine x402 seller port")
        actual_port = int(sockets[0].getsockname()[1])
        resource_url = f"http://127.0.0.1:{actual_port}{resource_path}"
        requirement = XianX402PaymentRequirement(
            network=xian_network_id(args.chain_id),
            asset=args.asset,
            amount=args.amount,
            pay_to=seller.public_key,
            resource=resource_url,
            settlement_contract=args.settlement_contract,
            description="IntentKit x402 live localnet e2e",
        )
        service = X402SellerService(
            rpc_url=args.rpc_url,
            chain_id=args.chain_id,
            requirement=requirement,
            facilitator=facilitator,
            settlement_chi=args.settlement_chi,
        )
        service_ref["service"] = service
        with (
            patch.object(
                IntentKitTool,
                "get_context",
                return_value=context,
            ),
            patch.object(AgentData, "get", new=read_agent),
            patch.object(AgentData, "patch", new=store_agent),
            patch.object(
                X402Order,
                "create",
                new=capture_order,
            ),
        ):
            buyer, opening, balance = await prepare_buyer(
                args, context.agent, facilitator, seller.public_key
            )
            skill_output = await skill._arun(
                method="GET",
                url=resource_url,
                max_value=args.max_value,
                timeout=args.timeout_seconds,
                idempotency_key=f"intentkit-x402-{args.run_id}",
            )
    finally:
        await runner.cleanup()

    service = service_ref["service"]
    if service.payment_payload is None:
        raise RuntimeError("IntentKit x402 request did not submit a payment payload")
    if service.settlement_submission is None:
        raise RuntimeError("IntentKit x402 request did not settle on-chain")
    if not created_orders:
        raise RuntimeError("IntentKit x402 request did not record an order")

    order = created_orders[0]
    return normalize_value(
        {
            "ok": True,
            "resource": resource_url,
            "request_count": service.request_count,
            "buyer": buyer,
            "opening": opening,
            "funded_balance_after_opening": balance,
            "seller": seller.public_key,
            "facilitator": facilitator.public_key,
            "requirement": requirement.to_payment_required(),
            "payment": service.payment_payload.to_dict(),
            "payment_id": service.payment_payload.payment_id,
            "settlement": normalize_submission(service.settlement_submission),
            "order": order.model_dump(),
            "skill_output": skill_output,
        }
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run an IntentKit Xian-native x402 live localnet smoke test.",
    )
    parser.add_argument(
        "--config",
        help="JSON config file. Prefer this for private keys so they do not appear in argv.",
    )
    parser.add_argument("--rpc-url")
    parser.add_argument("--chain-id")
    parser.add_argument("--settlement-contract")
    parser.add_argument("--founder-account-file")
    parser.add_argument(
        "--contract-source",
        default=str(
            Path(__file__).resolve().parents[2]
            / "xian-py/examples/x402_exact/contracts/x402_settlement.s.py"
        ),
    )
    parser.add_argument("--run-id")
    parser.add_argument("--asset", default="currency")
    parser.add_argument("--amount", default="0.001")
    parser.add_argument("--max-value", type=int, default=1)
    parser.add_argument("--settlement-chi", type=int, default=15_000)
    parser.add_argument("--seller-port", type=int, default=0)
    parser.add_argument("--timeout-seconds", type=float, default=60.0)
    parser.add_argument("--agent-id", default="localnet-intentkit-x402-agent")
    parser.add_argument("--chat-id", default="localnet-intentkit-x402-chat")
    parser.add_argument("--user-id", default="localnet-e2e")
    return parser


def config_values(args: argparse.Namespace) -> dict[str, Any]:
    values = vars(args).copy()
    config_path = values.get("config")
    if config_path:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise SystemExit("Smoke config must be a JSON object")
        for raw_key, value in config.items():
            key = str(raw_key).replace("-", "_")
            if key not in values:
                raise SystemExit(f"Unknown smoke config key: {raw_key}")
            if value is not None:
                values[key] = value

    return values


def resolve_args(args: argparse.Namespace) -> argparse.Namespace:
    values = config_values(args)
    missing = [
        f"--{key.replace('_', '-')}"
        for key in REQUIRED_CONFIG_FIELDS
        if values.get(key) in (None, "")
    ]
    if missing:
        raise SystemExit(
            "Missing required smoke options: "
            + ", ".join(missing)
            + ". Provide them as CLI args or in --config."
        )

    for key in (
        "agent_id",
        "amount",
        "asset",
        "chain_id",
        "chat_id",
        "rpc_url",
        "run_id",
        "settlement_contract",
        "user_id",
    ):
        values[key] = str(values[key])
    for key in ("max_value", "seller_port", "settlement_chi"):
        values[key] = int(values[key])
    values["timeout_seconds"] = float(values["timeout_seconds"])
    return argparse.Namespace(**values)


def main(argv: list[str] | None = None) -> int:
    args = resolve_args(build_parser().parse_args(argv))
    with redirect_stdout(sys.stderr):
        payload = asyncio.run(run_smoke(args))
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
