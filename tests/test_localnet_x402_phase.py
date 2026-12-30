from __future__ import annotations

import importlib.util
import json
import stat
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

MODULE_PATH = Path(__file__).absolute().parents[1] / "scripts" / "localnet-e2e.py"
sys.path.insert(0, str(MODULE_PATH.parent))
SPEC = importlib.util.spec_from_file_location("localnet_e2e", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"unable to load {MODULE_PATH}")
localnet_e2e = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = localnet_e2e
SPEC.loader.exec_module(localnet_e2e)

SMOKE_MODULE_PATH = MODULE_PATH.with_name("intentkit-x402-localnet-smoke.py")
SMOKE_SPEC = importlib.util.spec_from_file_location(
    "intentkit_x402_localnet_smoke",
    SMOKE_MODULE_PATH,
)
if SMOKE_SPEC is None or SMOKE_SPEC.loader is None:
    raise RuntimeError(f"unable to load {SMOKE_MODULE_PATH}")
intentkit_x402_smoke = importlib.util.module_from_spec(SMOKE_SPEC)
sys.modules[SMOKE_SPEC.name] = intentkit_x402_smoke
SMOKE_SPEC.loader.exec_module(intentkit_x402_smoke)


class LocalnetBdsTests(unittest.IsolatedAsyncioTestCase):
    async def test_recovery_waits_for_verified_history_and_running_follower(self):
        def status(ready, running, alerts=()):
            return SimpleNamespace(
                indexed_height=10,
                spool_pending_count=0,
                raw={
                    "db_status": "ok",
                    "index_ready": ready,
                    "worker_running": running,
                    "alerts": list(alerts),
                },
            )

        # Reaching the target height mid-pass still leaves the follower's
        # error set, and the node refuses a retention watermark until it clears.
        mid_pass = status(True, True, [{"level": "error", "code": "indexing_failed"}])
        healthy = status(True, True)
        client = SimpleNamespace(
            get_bds_status=AsyncMock(
                side_effect=[status(False, True), status(True, False), mid_pass, healthy]
            )
        )
        with patch.object(localnet_e2e.asyncio, "sleep", new_callable=AsyncMock):
            recovered = await localnet_e2e.wait_for_bds_recovered(
                client, target_height=10, timeout_seconds=1
            )
        self.assertEqual(recovered, healthy.raw)


class LocalnetX402PhaseTests(unittest.TestCase):
    def test_smoke_command_reads_the_current_config_on_every_run(self) -> None:
        command = [
            sys.executable,
            "-c",
            "import os, pathlib; print(pathlib.Path(os.environ['CONFIG']).read_text())",
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config"
            env = {"CONFIG": path.name}
            for value in ("first", "second"):
                path.write_text(value)
                result = localnet_e2e.run_cmd(command, cwd=path.parent, env=env)
                self.assertEqual(value, result.stdout.strip())
            path.unlink()
            with self.assertRaisesRegex(localnet_e2e.E2EError, "FileNotFoundError"):
                localnet_e2e.run_cmd(command, cwd=path.parent, env=env)

    def test_x402_phase_is_part_of_five_node_e2e_sequence(self) -> None:
        phase_names = localnet_e2e.E2ERunner.phase_names()
        x402_index = phase_names.index("03-x402-exact")

        self.assertEqual("03-atomic-rollback", phase_names[x402_index - 1])
        self.assertEqual("03-intentkit-x402", phase_names[x402_index + 1])
        self.assertEqual("04-periodic-load", phase_names[x402_index + 2])

    def test_x402_phase_inputs_are_wired_for_runner_and_cli(self) -> None:
        self.assertTrue(localnet_e2e.X402_CONTRACT_SOURCE.exists())
        self.assertTrue(localnet_e2e.INTENTKIT_X402_SMOKE_SCRIPT.exists())
        self.assertEqual(Decimal("0.001"), localnet_e2e.X402_PAYMENT_AMOUNT)

        args = localnet_e2e.build_parser().parse_args(
            [
                "--suite",
                "x402",
                "--no-build",
            ]
        )

        self.assertEqual("x402", args.suite)
        self.assertFalse(args.intentkit_x402)

    def test_intentkit_x402_phase_is_opt_in(self) -> None:
        args = localnet_e2e.build_parser().parse_args(
            [
                "--suite",
                "intentkit-x402",
                "--intentkit-x402",
                "--no-build",
            ]
        )

        self.assertEqual("intentkit-x402", args.suite)
        self.assertTrue(args.intentkit_x402)

    def test_parse_json_stdout_accepts_prefixed_logs(self) -> None:
        payload = localnet_e2e.parse_json_stdout(
            'log line\n{"timestamp": "noise"}\n{\n  "ok": true,\n  "value": 42\n}\n',
            label="test script",
        )

        self.assertEqual({"ok": True, "value": 42}, payload)

    def test_normalize_value_sorts_nested_dicts_for_stable_state_comparison(self) -> None:
        normalized = localnet_e2e.normalize_value({"outer": {"b": Decimal("2"), "a": Decimal("1")}})

        self.assertEqual(["outer"], list(normalized))
        self.assertEqual(["a", "b"], list(normalized["outer"]))

    def test_indexed_transaction_report_serializes_typed_v2_sdk_values(self) -> None:
        from xian_runtime_types.encoding import decode_wire_numbers

        wire = {
            "fee": {"__fixed__": "9007199254740993.000000000000000000000000000001"},
            "attributes": [{"__time__": [2026, 11, 11, 1, 0, 0, 0]}, {"__bytes__": "ff"}],
        }
        normalized = localnet_e2e.normalize_value(decode_wire_numbers(wire))
        self.assertEqual(
            json.loads(json.dumps(normalized)),
            {"fee": wire["fee"]["__fixed__"], "attributes": wire["attributes"]},
        )

    def test_intentkit_receipt_events_serialize_v2_amounts(self) -> None:
        from xian_runtime_types.encoding import decode_wire_numbers

        amount = "9007199254740993.000000000000000000000000000001"
        events = decode_wire_numbers([{"data": {"amount": {"__fixed__": amount}}}])
        receipt = SimpleNamespace(success=True, execution={"events": events})
        submission = SimpleNamespace(
            submitted=True, admission="unknown", finalized=True, receipt=receipt
        )
        report = intentkit_x402_smoke.normalize_submission(submission)
        self.assertEqual(json.loads(json.dumps(report))["events"], [{"data": {"amount": amount}}])
        self.assertEqual("unknown", report["admission"])
        self.assertIs(report["success"], True)
        submission.finalized = False
        unfinalized = intentkit_x402_smoke.normalize_submission(submission)
        self.assertIsNone(unfinalized["success"])
        self.assertEqual([], unfinalized["events"])

    def test_opening_must_transfer_from_the_provisioned_wallet(self) -> None:
        transfer = {
            "contract": "currency",
            "event": "Transfer",
            "signer": "buyer",
            "data_indexed": {"from": "buyer", "to": "seller"},
            "data": {"amount": "1.5"},
        }
        receipt = {"success": True, "finalized": True, "events": [transfer]}
        localnet_e2e.verify_intentkit_opening(receipt, "buyer", "seller")
        for changed in (
            {"success": False},
            {"finalized": False},
            {"events": []},
            {"events": [dict(transfer, signer="different")]},
            {"events": [dict(transfer, data={"amount": "0.5"})]},
        ):
            with self.assertRaises(localnet_e2e.E2EError):
                localnet_e2e.verify_intentkit_opening(receipt | changed, "buyer", "seller")

    def test_write_private_json_uses_owner_only_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "smoke-config.json"

            localnet_e2e.write_private_json(path, {"secret": "localnet-test-key"})

            self.assertEqual(0o600, stat.S_IMODE(path.stat().st_mode))
            self.assertEqual({"secret": "localnet-test-key"}, json.loads(path.read_text()))

    def test_smoke_config_supplies_private_inputs_without_cli_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "smoke-config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "founder_account_file": "founder-account.json",
                        "chain_id": "xian-localnet-1",
                        "rpc_url": "http://127.0.0.1:26657",
                        "run_id": "test-run",
                        "settlement_contract": "con_x402_test",
                    }
                ),
                encoding="utf-8",
            )

            args = intentkit_x402_smoke.resolve_args(
                intentkit_x402_smoke.build_parser().parse_args(["--config", str(config_path)])
            )

        self.assertEqual("founder-account.json", args.founder_account_file)
        self.assertEqual("http://127.0.0.1:26657", args.rpc_url)
        self.assertEqual(1, args.max_value)


if __name__ == "__main__":
    unittest.main()
