from __future__ import annotations

import asyncio
import copy
import importlib.util
import inspect
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, create_autospec, patch

MODULE_PATH = Path(__file__).absolute().parents[1] / "scripts" / "localnet-e2e.py"
sys.path.insert(0, str(MODULE_PATH.parent))

localnet_e2e_phases = importlib.import_module("localnet_e2e_phases")

if "localnet_e2e" in sys.modules:
    localnet_e2e = sys.modules["localnet_e2e"]
else:
    SPEC = importlib.util.spec_from_file_location("localnet_e2e", MODULE_PATH)
    if SPEC is None or SPEC.loader is None:
        raise RuntimeError(f"unable to load {MODULE_PATH}")
    localnet_e2e = importlib.util.module_from_spec(SPEC)
    sys.modules[SPEC.name] = localnet_e2e
    SPEC.loader.exec_module(localnet_e2e)


class LocalnetE2EExpansionTests(unittest.TestCase):
    def test_members_vote_rejects_missing_or_ambiguous_receipt_ids(self):
        args = localnet_e2e.build_parser().parse_args([])
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.object(localnet_e2e, "OUTPUT_ROOT", Path(tmpdir)),
        ):
            runner = localnet_e2e.E2ERunner(args)
        event = {
            "contract": "validators",
            "event": "ValidatorProposalSubmitted",
            "data_indexed": {"proposal_id": 1},
        }
        for events in (
            [],
            [event, event],
            [dict(event, data_indexed={"proposal_id": 0})],
            [dict(event, data_indexed={"proposal_id": True})],
            [dict(event, data_indexed={"proposal_id": "1"})],
        ):
            runner.submit_tx = AsyncMock(return_value={"events": events})
            with (
                self.subTest(events=events),
                self.assertRaisesRegex(localnet_e2e.E2EError, "expected one positive proposal ID"),
            ):
                asyncio.run(
                    runner.approve_members_vote(
                        object(),
                        [],
                        type_of_vote="update_policy",
                        arg={},
                        label_prefix="invalid receipt",
                    )
                )

    def test_signed_admission_fixture_reaches_native_depth_rejection(self):
        # The node's native transaction admission, from the locked environment.
        from xian_vm_core import decode_and_validate_transaction

        wallet = localnet_e2e.Wallet(private_key="42" * 32)
        payload = {
            "chain_id": "local-fixture",
            "contract": "con_probe",
            "function": "accept_nested",
            "kwargs": {"nested": {"next": "leaf"}},
            "nonce": 0,
            "sender": wallet.public_key,
            "chi_supplied": 100,
        }
        ordinary = localnet_e2e.tr.prepare_transaction(localnet_e2e.tr.create_tx(payload, wallet))
        fixture = localnet_e2e.tr.prepare_transaction(
            localnet_e2e.signed_admission_fixture(payload, wallet)
        )
        self.assertEqual(fixture.json_bytes, ordinary.json_bytes)
        decode_and_validate_transaction(fixture.submitted_bytes, payload["chain_id"])

        payload["kwargs"]["nested"] = localnet_e2e.nested_json_value(
            localnet_e2e.MAX_CANONICAL_JSON_DEPTH + 1
        )
        with self.assertRaisesRegex(ValueError, "persistent value traversal limit exceeded"):
            localnet_e2e.tr.create_tx(payload, wallet)
        prepared = localnet_e2e.tr.prepare_transaction(
            localnet_e2e.signed_admission_fixture(payload, wallet)
        )
        with self.assertRaisesRegex(ValueError, "recursion limit exceeded"):
            decode_and_validate_transaction(prepared.submitted_bytes, payload["chain_id"])

    def test_invalid_fstring_fixture_is_rejected_by_the_compiler(self) -> None:
        import xian_compiler_core
        from contracting.artifacts import compile_contract_source

        with self.assertRaisesRegex(
            xian_compiler_core.CompilerError, localnet_e2e.INVALID_FSTRING_DIAGNOSTIC
        ):
            compile_contract_source(
                module_name="con_invalid_fstring",
                source=localnet_e2e.INVALID_FSTRING_SOURCE,
            )

    def test_failed_phase_is_saved_even_when_diagnostics_fail(self):
        import json

        args = localnet_e2e.build_parser().parse_args([])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
            with patch.object(
                localnet_e2e,
                "collect_failure_diagnostics",
                AsyncMock(side_effect=RuntimeError("Docker unavailable")),
            ):
                with self.assertRaisesRegex(ValueError, "original failure"):
                    asyncio.run(
                        runner.run_phase(
                            "23-committed-nonce",
                            AsyncMock(side_effect=ValueError("original failure")),
                        )
                    )
            result = json.loads((runner.output_dir / "23-committed-nonce.json").read_text())
        self.assertFalse(result["ok"])
        self.assertIn("original failure", result["details"]["error"])
        self.assertIn("Docker unavailable", result["details"]["diagnostics_error"])

    def test_abci_consistency_phase_fails_on_app_hash_divergence(self) -> None:
        args = localnet_e2e.build_parser().parse_args([])
        deployment_client = create_autospec(localnet_e2e.XianAsync, instance=True)
        deployment_client.deploy_contract.return_value = object()

        @asynccontextmanager
        async def client(*_args):
            yield deployment_client

        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
            runner.nodes = [self._node(0, "http://127.0.0.1:26657")]
            runner.network = {"chain_id": "local-test"}
            with (
                patch.object(runner, "client", client),
                patch.object(runner, "wait_for_uniform_node_state", new_callable=AsyncMock),
                patch.object(localnet_e2e, "ensure_positive_submission", return_value={}),
                patch.object(localnet_e2e, "check_live_abci", new_callable=AsyncMock),
                patch.object(
                    localnet_e2e,
                    "compare_app_hash_window",
                    new_callable=AsyncMock,
                    return_value={"ok": False},
                ),
            ):
                with self.assertRaisesRegex(localnet_e2e.E2EError, "app hashes diverged"):
                    asyncio.run(runner.abci_consistency_phase(object()))

    def test_secondary_bds_owns_and_cleans_up_its_database_volume(self) -> None:
        args = localnet_e2e.build_parser().parse_args([])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
            with (
                patch.object(localnet_e2e.subprocess, "run") as remove,
                patch.object(localnet_e2e, "run_cmd") as run,
                patch.object(
                    localnet_e2e,
                    "wait_for_container_state",
                    new_callable=AsyncMock,
                    return_value="healthy",
                ),
            ):
                run.return_value.stdout = "127.0.0.1:32123\n"
                asyncio.run(runner.start_secondary_bds_postgres())
                command = run.call_args_list[0].args[0]
                self.assertEqual(command[command.index("--volume") + 1], "/var/lib/postgresql")
                self.assertIn("SELECT 1", command[command.index("--health-cmd") + 1])
                self.assertIn("-v", remove.call_args.args[0])
                runner.cleanup_secondary_bds_postgres()
                self.assertEqual(
                    remove.call_args.args[0],
                    [
                        "docker",
                        "rm",
                        "-f",
                        "-v",
                        runner.secondary_bds_container_name(),
                    ],
                )

    def test_nested_uv_commands_preserve_patch_python_version(self) -> None:
        expected = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

        self.assertEqual(localnet_e2e.CURRENT_UV_PYTHON, expected)

    def test_reward_bucket_total_combines_operator_and_delegator_pool_rewards(self) -> None:
        rewards = {
            "validator_reward": {
                "validator-1": {"__fixed__": "1.25"},
                "validator-2": "0.75",
            },
            "delegator_pool_reward": {
                "validators": Decimal("0.50"),
            },
        }

        self.assertEqual(
            Decimal("2.50"),
            localnet_e2e.reward_bucket_total(
                rewards,
                "validator_reward",
                "delegator_pool_reward",
            ),
        )

    @staticmethod
    def _node(
        index: int,
        rpc_url: str,
        *,
        bds_node: bool = False,
    ) -> localnet_e2e.LocalnetNode:
        return localnet_e2e.LocalnetNode(
            index=index,
            moniker=f"node-{index}",
            rpc_url=rpc_url,
            rpc_port=26657 + index,
            p2p_port=26656 + index,
            metrics_port=26660 + index,
            abci_container=f"xian-node-{index}",
            cometbft_container=f"xian-node-{index}",
            account_public_key=f"pub-{index}",
            account_private_key=f"priv-{index}",
            bds_node=bds_node,
        )

    def test_atomic_and_throughput_phases_are_in_five_node_sequence(self) -> None:
        phase_names = localnet_e2e.E2ERunner.phase_names()

        self.assertLess(
            phase_names.index("03-contract-orchestration"),
            phase_names.index("03-atomic-rollback"),
        )
        self.assertLess(
            phase_names.index("03-atomic-rollback"),
            phase_names.index("03-x402-exact"),
        )
        self.assertEqual(
            "08-throughput-mix",
            phase_names[phase_names.index("07-dex-automation-recovery") + 1],
        )
        self.assertEqual(
            "08-simulator-load",
            phase_names[phase_names.index("08-throughput-mix") + 1],
        )

    def test_phase_registry_is_separate_from_runner_execution(self) -> None:
        self.assertEqual(
            localnet_e2e_phases.phase_names(),
            localnet_e2e.E2ERunner.phase_names(),
        )
        self.assertEqual(
            {
                "05-burst-load",
                "07-dex-mixed",
                "08-throughput-mix",
            },
            {phase.name for phase in localnet_e2e_phases.PHASE_SPECS if not phase.uses_session},
        )
        for phase in localnet_e2e_phases.PHASE_SPECS:
            self.assertTrue(
                hasattr(localnet_e2e.E2ERunner, phase.method_name),
                msg=f"missing phase method for {phase.name}: {phase.method_name}",
            )

    def test_retrieval_phase_covers_direct_bds_transaction_queries(self) -> None:
        phase_source = inspect.getsource(localnet_e2e.E2ERunner.retrieval_phase)
        query_surface_source = inspect.getsource(localnet_e2e.exercise_bds_query_surface)

        self.assertIn("assert_canonical_bds_tx_payload", phase_source)
        self.assertIn("exercise_bds_query_surface", phase_source)
        self.assertIn("exercise_bds_db_schema_surface", phase_source)
        self.assertIn("bds_db_schema_surface", phase_source)
        self.assertIn("list_txs_for_block(block_height)", phase_source)
        self.assertIn("list_txs_for_block(block_hash)", phase_source)
        self.assertIn("list_txs_by_sender(sender", phase_source)
        self.assertIn("list_txs_by_contract(contract", phase_source)

        for route in (
            "/bds_status",
            "/bds_spool/limit=5/offset=0",
            "/blocks/limit=5/offset=0",
            "/block_by_hash/",
            "/tx/",
            "/txs_for_block/",
            "/addresses/limit=5/offset=0",
            "/contract_summary/",
            "/events_for_tx/",
            "/recent_events/limit=5/offset=0",
            "/token_balances/",
            "/token_contracts/limit=5/offset=0",
            "/state_history/",
            "/state_previous/",
            "/state_for_tx/",
            "/state_for_block/",
            "/developer_rewards/",
            "/state_patch_bundles",
            "/state_patches/limit=5/offset=0",
            "/state_changes_for_patch/",
        ):
            self.assertIn(route, query_surface_source)

        for table in (
            "addresses",
            "bds_meta",
            "blocks",
            "contracts",
            "events",
            "rewards",
            "state",
            "state_changes",
            "state_patches",
            "transactions",
        ):
            self.assertIn(table, localnet_e2e.BDS_REQUIRED_TABLE_COLUMNS)

        for table in (
            "blocks",
            "transactions",
            "events",
            "state",
            "state_changes",
        ):
            self.assertIn(table, localnet_e2e.BDS_REQUIRED_TABLE_INDEXES)

    def test_bds_tx_payload_contract_rejects_legacy_hash_alias(self) -> None:
        with self.assertRaisesRegex(localnet_e2e.E2EError, "legacy hash field"):
            localnet_e2e.assert_canonical_bds_tx_payload(
                {"hash": "TX-1", "tx_hash": "TX-1"},
                label="legacy",
            )

        with self.assertRaisesRegex(localnet_e2e.E2EError, "missing tx_hash"):
            localnet_e2e.assert_canonical_bds_tx_payload({}, label="missing")

        localnet_e2e.assert_canonical_bds_tx_payload(
            {"tx_hash": "TX-1"},
            label="canonical",
            expected_tx_hash="TX-1",
        )

    def test_bds_surface_query_contract_validates_shapes_and_counts(self) -> None:
        localnet_e2e.assert_bds_surface_query_result(
            localnet_e2e.BdsSurfaceQuerySpec("list", "/items", "list", min_count=1),
            [{"id": 1}],
        )
        localnet_e2e.assert_bds_surface_query_result(
            localnet_e2e.BdsSurfaceQuerySpec("page", "/items", "dict", min_count=1),
            {"items": [{"id": 1}]},
        )
        localnet_e2e.assert_bds_surface_query_result(
            localnet_e2e.BdsSurfaceQuerySpec("nullable", "/missing", "any"),
            None,
        )

        with self.assertRaisesRegex(localnet_e2e.E2EError, "expected list"):
            localnet_e2e.assert_bds_surface_query_result(
                localnet_e2e.BdsSurfaceQuerySpec("bad", "/bad", "list"),
                {},
            )
        with self.assertRaisesRegex(localnet_e2e.E2EError, "expected at least 2"):
            localnet_e2e.assert_bds_surface_query_result(
                localnet_e2e.BdsSurfaceQuerySpec("short", "/short", "list", min_count=2),
                [{"id": 1}],
            )
        with self.assertRaisesRegex(localnet_e2e.E2EError, "did not include expected tx_hash"):
            localnet_e2e.assert_bds_surface_query_result(
                localnet_e2e.BdsSurfaceQuerySpec(
                    "missing-tx",
                    "/txs",
                    "list",
                    contains_tx_hash="TX-2",
                ),
                [{"tx_hash": "TX-1"}],
            )

    def test_bds_db_schema_contract_validates_tables_indexes_rows_and_probes(self) -> None:
        snapshot = {
            "tables": sorted(localnet_e2e.BDS_REQUIRED_TABLE_COLUMNS),
            "columns": {
                table: sorted(columns)
                for table, columns in localnet_e2e.BDS_REQUIRED_TABLE_COLUMNS.items()
            },
            "indexes": {
                table: sorted(indexes)
                for table, indexes in localnet_e2e.BDS_REQUIRED_TABLE_INDEXES.items()
            },
            "row_counts": {
                table: (1 if table in localnet_e2e.BDS_NON_EMPTY_TABLES else 0)
                for table in localnet_e2e.BDS_REQUIRED_TABLE_COLUMNS
            },
            "probes": {
                "transaction_sample": True,
                "block_sample": True,
                "state_sample": True,
                "state_history_sample": True,
                "event_for_tx_sample": True,
            },
        }
        localnet_e2e.assert_bds_db_schema_snapshot(snapshot)

        missing_table = copy.deepcopy(snapshot)
        missing_table["tables"].remove("transactions")
        with self.assertRaisesRegex(localnet_e2e.E2EError, "missing tables"):
            localnet_e2e.assert_bds_db_schema_snapshot(missing_table)

        missing_column = copy.deepcopy(snapshot)
        missing_column["columns"]["transactions"].remove("hash")
        with self.assertRaisesRegex(localnet_e2e.E2EError, "missing columns"):
            localnet_e2e.assert_bds_db_schema_snapshot(missing_column)

        missing_index = copy.deepcopy(snapshot)
        missing_index["indexes"]["transactions"].remove("transactions_pkey")
        with self.assertRaisesRegex(localnet_e2e.E2EError, "missing indexes"):
            localnet_e2e.assert_bds_db_schema_snapshot(missing_index)

        empty_required_table = copy.deepcopy(snapshot)
        empty_required_table["row_counts"]["events"] = 0
        with self.assertRaisesRegex(localnet_e2e.E2EError, "expected indexed rows"):
            localnet_e2e.assert_bds_db_schema_snapshot(empty_required_table)

        failed_probe = copy.deepcopy(snapshot)
        failed_probe["probes"]["event_for_tx_sample"] = False
        with self.assertRaisesRegex(localnet_e2e.E2EError, "sample probes failed"):
            localnet_e2e.assert_bds_db_schema_snapshot(failed_probe)

    def test_orchestration_phase_covers_pending_callback_overlay(self) -> None:
        workload_dir = Path(__file__).resolve().parents[1] / "workloads" / "e2e"
        controller_source = (workload_dir / "pending_overlay_controller.py").read_text()
        adapter_source = (workload_dir / "pending_overlay_adapter.py").read_text()
        compiler_security_source = (workload_dir / "compiler_security_probe.py").read_text()
        phase_source = inspect.getsource(localnet_e2e.E2ERunner.contract_orchestration_phase)

        self.assertIn("adapter_spend_public", controller_source)
        self.assertIn("get_active_public_spend_remaining", adapter_source)
        self.assertIn("adapter did not see the controller's pending spend budget", adapter_source)
        self.assertIn("pending_overlay_path", phase_source)
        self.assertIn("orchestration-pending-overlay", phase_source)
        self.assertIn("read_shadowed_now", compiler_security_source)
        self.assertIn("record_storage_shadow", compiler_security_source)
        self.assertIn("compiler_security_path", phase_source)
        self.assertIn("orchestration-bad-fstring-source", phase_source)
        self.assertIn("over-depth canonical transaction", phase_source)

    def test_validator_governance_phase_covers_selection_mode_switches(self) -> None:
        phase_source = inspect.getsource(localnet_e2e.E2ERunner.validator_governance_phase)

        self.assertIn('"selection_mode": "auto_top_n"', phase_source)
        self.assertIn('"selection_mode": "hybrid"', phase_source)
        self.assertIn("hybrid-rebalance-before-standby-approval", phase_source)
        self.assertIn("hybrid mode admitted a registered candidate", phase_source)
        self.assertIn('"selection_mode": "manual"', phase_source)

    def test_fee_probe_applies_governed_split_and_unused_budget(self) -> None:
        self.assertEqual(
            (Decimal("0.60"), Decimal("0.10"), Decimal("0.10"), Decimal("0.20")),
            localnet_e2e.E2E_GOVERNED_REWARD_SPLIT,
        )
        outputs = {
            "validator_reward": {"validator": "2"},
            "delegator_pool_reward": {"delegator": "1"},
            "foundation_reward": {"foundation": "0.5"},
            "developer_reward": {"developer": "1"},
        }
        total, actual, expected = localnet_e2e.verify_reward_totals(
            outputs, Decimal(110), Decimal(20), 120
        )
        self.assertEqual(total, Decimal("5.5"))
        self.assertEqual(actual, expected)
        self.assertEqual(actual["validators"], Decimal("3.0"))
        self.assertEqual(actual["burn"], Decimal("1.0"))
        outputs["validator_reward"]["validator"] = "2.1"
        with self.assertRaisesRegex(localnet_e2e.E2EError, "governed reward"):
            localnet_e2e.verify_reward_totals(outputs, Decimal(110), Decimal(20), 120)

    def test_reward_governance_waits_for_committed_state_without_simulation(self):
        class RewardReadCompleted(Exception):
            pass

        expected = ["0.6", "0.1", "0.1", "0.2"]
        old = ["0.7", "0", "0", "0.3"]
        for initial in (expected, old):
            with self.subTest(initial=initial), tempfile.TemporaryDirectory() as tmpdir:
                args = localnet_e2e.build_parser().parse_args([])
                args.resume_dir = tmpdir
                runner = localnet_e2e.E2ERunner(args)
                runner.validator_wallets = [object() for _ in range(5)]
                runner.nodes = [self._node(i, f"http://node-{i}") for i in range(5)]
                runner.contracts["conflict"] = "con_probe"
                runner.fund_wallets = AsyncMock()
                runner.approve_members_vote = AsyncMock()
                client = create_autospec(localnet_e2e.XianAsync, instance=True)
                client.call.side_effect = AssertionError("Owned contract simulation forbidden")
                client.get_state.side_effect = RewardReadCompleted
                state = {f"node-{i}": expected for i in range(5)}
                observations = AsyncMock(side_effect=[{**state, "node-0": initial}, state])

                async def read_node_zero(*args):
                    # A vote can be approved on node3 before node0 commits it.
                    return expected if observations.await_count else initial

                @asynccontextmanager
                async def connected(*args):
                    yield client

                runner.client = connected
                with (
                    patch("localnet_runtime_safety_checks.invalid_registration_check", AsyncMock()),
                    patch.object(localnet_e2e, "query_state_from_all_nodes", observations),
                    patch.object(localnet_e2e, "latest_heights", AsyncMock(return_value={})),
                    patch.object(
                        localnet_e2e, "fetch_abci_query", AsyncMock(side_effect=read_node_zero)
                    ) as query,
                    self.assertRaises(RewardReadCompleted),
                ):
                    asyncio.run(runner.validator_governance_phase(object()))
                query.assert_awaited_once()
                self.assertEqual(query.await_args.args[2], "/get/rewards.S:value")
                client.call.assert_not_awaited()
                self.assertEqual(observations.await_count, 1 if initial == expected else 2)

    def test_cli_exposes_throughput_mix_sizing_knobs(self) -> None:
        args = localnet_e2e.build_parser().parse_args(
            [
                "--start-phase",
                "08-throughput-mix",
                "--resume-dir",
                "/tmp/localnet-e2e",
                "--no-bootstrap",
                "--no-build",
                "--transfer-fanout-ops",
                "12",
                "--contract-heavy-ops",
                "7",
                "--throughput-wallet-count",
                "3",
                "--throughput-submit-workers",
                "4",
                "--contract-heavy-rounds",
                "5",
            ]
        )

        self.assertEqual("08-throughput-mix", args.start_phase)
        self.assertEqual(12, args.transfer_fanout_ops)
        self.assertEqual(7, args.contract_heavy_ops)
        self.assertEqual(3, args.throughput_wallet_count)
        self.assertEqual(4, args.throughput_submit_workers)
        self.assertEqual(5, args.contract_heavy_rounds)

    def test_default_client_config_uses_localnet_rpc_timeout(self) -> None:
        args = localnet_e2e.build_parser().parse_args(
            [
                "--rpc-timeout-seconds",
                "123",
            ]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)

        config = runner.default_client_config()

        self.assertEqual(123, config.submission.timeout_seconds)
        self.assertEqual(0.5, config.submission.poll_interval_seconds)

    def test_finalize_summary_includes_phase_stabilizations(self) -> None:
        args = localnet_e2e.build_parser().parse_args([])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.phase_stabilizations = [
            {
                "phase": "02-xian-py-smoke",
                "recovery": {
                    "lagging": [],
                    "restarts": [],
                },
            }
        ]

        summary = asyncio.run(runner.finalize_summary())

        self.assertEqual(runner.phase_stabilizations, summary["phase_stabilizations"])

    def test_normalize_receipt_keeps_lookup_height(self) -> None:
        submission = SimpleNamespace(
            submitted=True,
            admission="unknown",
            finalized=True,
            message=None,
            tx_hash="tx-hash",
            nonce=7,
            chi_supplied=123,
            receipt=SimpleNamespace(
                success=True,
                message=None,
                execution={"state": [], "events": [], "chi_used": 11},
                raw={"result": {"height": "42", "index": "3"}},
            ),
        )

        receipt = localnet_e2e.normalize_receipt(submission, label="demo")

        self.assertEqual(42, receipt["height"])
        self.assertEqual(3, receipt["tx_index"])
        self.assertEqual("unknown", receipt["admission"])
        self.assertIs(receipt["success"], True)
        submission.finalized = False
        pending = localnet_e2e.normalize_receipt(submission, label="demo")
        self.assertIsNone(pending["success"])
        self.assertIsNone(pending["height"])

    def test_commit_admission_without_execution_receipt_cannot_pass(self) -> None:
        submission = SimpleNamespace(
            submitted=True,
            admission="accepted",
            finalized=True,
            mode="commit",
            message=None,
            response={},
            receipt=None,
        )
        with self.assertRaisesRegex(localnet_e2e.E2EError, "receipt missing"):
            localnet_e2e.ensure_positive_submission(submission, label="demo")

    def test_max_receipt_height_uses_lagged_transaction_heights(self) -> None:
        self.assertEqual(
            57,
            localnet_e2e.max_receipt_height(
                [{"height": "41"}, {"height": 57}, {"height": None}],
                fallback=50,
            ),
        )

    def test_workload_subprocess_inherits_localnet_rpc_timeout(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "123"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        captured_cmd = []

        def fake_run_cmd(cmd, *, cwd):
            captured_cmd.extend(cmd)
            return SimpleNamespace(stdout='{"scenario":"transfer_fanout","ok":true}')

        with patch.object(localnet_e2e, "run_cmd", side_effect=fake_run_cmd):
            asyncio.run(runner.run_localnet_workload(scenario="transfer_fanout"))

        timeout_flag_index = captured_cmd.index("--receipt-timeout-seconds")
        self.assertEqual("123.0", captured_cmd[timeout_flag_index + 1])

    def test_latest_heights_best_effort_keeps_partial_statuses(self) -> None:
        nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
            self._node(2, "http://node-2"),
        ]

        async def fake_latest_height(_session, rpc_url: str) -> int:
            if rpc_url.endswith("node-1"):
                raise TimeoutError("node is wedged")
            return {"http://node-0": 41, "http://node-2": 39}[rpc_url]

        with patch.object(localnet_e2e, "latest_height", side_effect=fake_latest_height):
            statuses = asyncio.run(localnet_e2e.latest_heights_best_effort(None, nodes))

        self.assertEqual({"ok": True, "height": 41}, statuses["node-0"])
        self.assertEqual({"ok": True, "height": 39}, statuses["node-2"])
        self.assertFalse(statuses["node-1"]["ok"])
        self.assertIn("TimeoutError", statuses["node-1"]["error"])

    def test_wait_for_height_requires_catchup_complete(self) -> None:
        responses = [
            {
                "result": {
                    "sync_info": {
                        "latest_block_height": "42",
                        "catching_up": True,
                    }
                }
            },
            {
                "result": {
                    "sync_info": {
                        "latest_block_height": "42",
                        "catching_up": False,
                    }
                }
            },
        ]

        async def fake_fetch_json(_session, _url: str, *, timeout: float):
            return responses.pop(0)

        with (
            patch.object(localnet_e2e, "fetch_json", side_effect=fake_fetch_json),
            patch.object(localnet_e2e.asyncio, "sleep", AsyncMock()),
        ):
            height = asyncio.run(
                localnet_e2e.wait_for_height(
                    None,
                    "http://node-1",
                    42,
                    timeout_seconds=5,
                )
            )

        self.assertEqual(42, height)
        self.assertEqual([], responses)

    def test_stabilize_nodes_can_recover_to_highest_observed_height(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
        ]
        runner.recover_lagging_nodes = AsyncMock(return_value={"lagging": [], "restarts": []})
        statuses = {
            "node-0": {"ok": True, "height": 12},
            "node-1": {"ok": False, "error": "TimeoutError: node is wedged"},
        }

        with patch.object(localnet_e2e, "latest_heights_best_effort", return_value=statuses):
            result = asyncio.run(
                runner.stabilize_nodes(
                    None,
                    reason="unit test",
                    timeout_seconds=7,
                    min_target_height=10,
                    allow_restarts=True,
                )
            )

        runner.recover_lagging_nodes.assert_awaited_once_with(
            None,
            target_height=12,
            timeout_seconds=7,
            restart_lagging=True,
        )
        self.assertEqual("unit test", result["reason"])
        self.assertEqual(12, result["target_height"])
        self.assertEqual(0, result["advance_blocks"])
        self.assertTrue(result["allow_restarts"])
        self.assertEqual(statuses, result["snapshot"])

    def test_stabilize_nodes_fails_lagging_nodes_without_restart(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
        ]
        runner.recover_lagging_nodes = AsyncMock(
            return_value={
                "lagging": [{"node": "node-1", "error": "TimeoutError: node is wedged"}],
                "restarts": [],
            }
        )
        statuses = {
            "node-0": {"ok": True, "height": 12},
            "node-1": {"ok": False, "error": "TimeoutError: node is wedged"},
        }

        with (
            patch.object(localnet_e2e, "latest_heights_best_effort", return_value=statuses),
            self.assertRaisesRegex(localnet_e2e.E2EError, "without restart"),
        ):
            asyncio.run(
                runner.stabilize_nodes(
                    None,
                    reason="phase boundary",
                    timeout_seconds=7,
                )
            )

        runner.recover_lagging_nodes.assert_awaited_once_with(
            None,
            target_height=12,
            timeout_seconds=7,
            restart_lagging=False,
        )

    def test_stabilize_nodes_can_require_height_progress(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
        ]
        runner.recover_lagging_nodes = AsyncMock(return_value={"lagging": [], "restarts": []})
        statuses = {
            "node-0": {"ok": True, "height": 12},
            "node-1": {"ok": True, "height": 11},
        }

        with patch.object(localnet_e2e, "latest_heights_best_effort", return_value=statuses):
            result = asyncio.run(
                runner.stabilize_nodes(
                    None,
                    reason="phase boundary",
                    timeout_seconds=7,
                    advance_blocks=1,
                )
            )

        runner.recover_lagging_nodes.assert_awaited_once_with(
            None,
            target_height=13,
            timeout_seconds=7,
            restart_lagging=False,
        )
        self.assertEqual(13, result["target_height"])
        self.assertEqual(1, result["advance_blocks"])

    def test_healthy_submission_node_skips_bds_and_lagging_nodes(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0", bds_node=True),
            self._node(1, "http://node-1"),
            self._node(2, "http://node-2"),
        ]

        async def fake_fetch_json(_session, url: str, *, timeout: float):
            heights = {
                "http://node-0/status": 50,
                "http://node-1/status": 10,
                "http://node-2/status": 49,
            }
            return {
                "result": {
                    "sync_info": {
                        "latest_block_height": str(heights[url]),
                        "catching_up": False,
                    }
                }
            }

        with (
            patch.object(localnet_e2e, "fetch_json", side_effect=fake_fetch_json),
            patch.object(localnet_e2e, "abci_query_responsive", AsyncMock(return_value=True)),
        ):
            selected = asyncio.run(runner.healthy_submission_node_index(None, preferred_index=0))

        self.assertEqual(2, selected)

    def test_healthy_submission_node_does_not_probe_bds_abci(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0", bds_node=True),
            self._node(1, "http://node-1"),
            self._node(2, "http://node-2"),
        ]
        status_urls = []
        abci_urls = []

        async def fake_fetch_json(_session, url: str, *, timeout: float):
            status_urls.append(url)
            return {
                "result": {
                    "sync_info": {
                        "latest_block_height": "100",
                        "catching_up": False,
                    }
                }
            }

        async def fake_abci_query_responsive(_session, rpc_url: str, *, timeout: float = 2.0):
            abci_urls.append(rpc_url)
            return True

        with (
            patch.object(localnet_e2e, "fetch_json", side_effect=fake_fetch_json),
            patch.object(
                localnet_e2e,
                "abci_query_responsive",
                side_effect=fake_abci_query_responsive,
            ),
        ):
            selected = asyncio.run(runner.healthy_submission_node_index(None, preferred_index=0))

        self.assertEqual(1, selected)
        self.assertEqual(["http://node-1/status", "http://node-2/status"], status_urls)
        self.assertEqual(["http://node-1", "http://node-2"], abci_urls)

    def test_healthy_submission_node_skips_unresponsive_abci_nodes(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0", bds_node=True),
            self._node(1, "http://node-1"),
            self._node(2, "http://node-2"),
        ]

        async def fake_fetch_json(_session, url: str, *, timeout: float):
            heights = {
                "http://node-0/status": 80,
                "http://node-1/status": 80,
                "http://node-2/status": 79,
            }
            return {
                "result": {
                    "sync_info": {
                        "latest_block_height": str(heights[url]),
                        "catching_up": False,
                    }
                }
            }

        async def fake_abci_query_responsive(_session, rpc_url: str, *, timeout: float = 2.0):
            return rpc_url == "http://node-2"

        with (
            patch.object(localnet_e2e, "fetch_json", side_effect=fake_fetch_json),
            patch.object(
                localnet_e2e,
                "abci_query_responsive",
                side_effect=fake_abci_query_responsive,
            ),
        ):
            selected = asyncio.run(runner.healthy_submission_node_index(None, preferred_index=1))

        self.assertEqual(2, selected)

    def test_healthy_submission_node_honors_excluded_indices(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0", bds_node=True),
            self._node(1, "http://node-1"),
            self._node(2, "http://node-2"),
        ]

        async def fake_fetch_json(_session, _url: str, *, timeout: float):
            return {
                "result": {
                    "sync_info": {
                        "latest_block_height": "90",
                        "catching_up": False,
                    }
                }
            }

        with (
            patch.object(localnet_e2e, "fetch_json", side_effect=fake_fetch_json),
            patch.object(localnet_e2e, "abci_query_responsive", AsyncMock(return_value=True)),
        ):
            selected = asyncio.run(
                runner.healthy_submission_node_index(
                    None,
                    preferred_index=1,
                    excluded_indices={1},
                )
            )

        self.assertEqual(2, selected)

    def test_next_nonce_with_rpc_failover_retries_on_read_timeout(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0", bds_node=True),
            self._node(1, "http://node-1"),
            self._node(2, "http://node-2"),
        ]
        runner.healthy_submission_node_index = AsyncMock(side_effect=[1, 2])
        wallet = SimpleNamespace(public_key="wallet-0")
        refresh_attempts = []

        class FakeClient:
            def __init__(self, node_index: int):
                self.node_index = node_index

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def refresh_nonce(self):
                refresh_attempts.append(self.node_index)
                if self.node_index == 1:
                    raise TimeoutError("nonce read stalled")
                return 17

        def fake_client(_wallet, node_index: int, _session):
            return FakeClient(node_index)

        runner.client = fake_client

        nonce, node_index = asyncio.run(
            runner.next_nonce_with_rpc_failover(
                None,
                wallet,
                preferred_index=1,
                excluded_indices={0},
                label="secondary-bds-claim-0",
            )
        )

        self.assertEqual(17, nonce)
        self.assertEqual(2, node_index)
        self.assertEqual([1, 2], refresh_attempts)
        calls = runner.healthy_submission_node_index.await_args_list
        self.assertEqual({0}, calls[0].kwargs["excluded_indices"])
        self.assertEqual({0, 1}, calls[1].kwargs["excluded_indices"])

    def test_broadcast_failover_uses_broadcast_response_hash(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [self._node(0, "http://node-0")]
        runner.network = {"chain_id": "test-chain"}
        runner.next_nonce_with_rpc_failover = AsyncMock(return_value=(7, 0))
        runner.healthy_submission_node_index = AsyncMock(return_value=0)
        runner.wait_for_tx_receipt_via_healthy_node = AsyncMock(
            return_value={
                "success": True,
                "message": None,
                "execution": {"state": [], "events": [], "chi_used": 10},
                "result": {"height": "12", "index": "0", "hash": "broadcast-hash"},
            }
        )
        wallet = SimpleNamespace(public_key="wallet-0")

        with (
            patch.object(
                localnet_e2e, "simulated_chi_supply", AsyncMock(return_value=257)
            ) as simulate,
            patch.object(localnet_e2e.tr, "create_tx", return_value={"signed": "tx"}) as create,
            patch.object(
                localnet_e2e.tr,
                "broadcast_tx_wait_async",
                AsyncMock(return_value={"result": {"code": 0, "hash": "broadcast-hash"}}),
            ),
        ):
            submission = asyncio.run(
                runner.send_tx_with_broadcast_failover(
                    None,
                    wallet,
                    "currency",
                    "transfer",
                    {"amount": 1, "to": "recipient"},
                    preferred_index=0,
                    excluded_indices=None,
                    label="transfer",
                    timeout_seconds=30,
                )
            )

        self.assertEqual("broadcast-hash", submission.tx_hash)
        self.assertEqual("accepted", submission.admission)
        # Without a chi the payload supplies the simulated chi from the nonce node.
        self.assertEqual("http://node-0", simulate.await_args.args[1])
        self.assertEqual(7, simulate.await_args.args[2]["nonce"])
        self.assertEqual(257, create.call_args.args[0]["chi_supplied"])
        self.assertEqual(257, submission.chi_supplied)
        receipt_call = runner.wait_for_tx_receipt_via_healthy_node.await_args
        self.assertEqual("broadcast-hash", receipt_call.args[2])

    def test_broadcast_failover_uses_receipts_without_inventing_admission(self) -> None:
        args = localnet_e2e.build_parser().parse_args([])
        with tempfile.TemporaryDirectory() as tmp_dir:
            args.resume_dir = tmp_dir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [self._node(0, "http://node-0")]
        runner.network = {"chain_id": "test-chain"}
        runner.next_nonce_with_rpc_failover = AsyncMock(return_value=(7, 0))
        runner.healthy_submission_node_index = AsyncMock(return_value=0)
        wait_for_receipt = AsyncMock(return_value={"success": True, "result": {}})
        runner.wait_for_tx_receipt_via_healthy_node = wait_for_receipt
        cases = (
            ({"error": {"message": "tx already exists in cache"}}, True, "unknown"),
            ({"result": {"code": 1, "codespace": "mempool"}}, False, "unknown"),
            ({"result": {"code": 1, "codespace": "xian"}}, True, "rejected"),
        )
        for reply, submitted, admission in cases:
            with (
                self.subTest(reply=reply),
                patch.object(localnet_e2e.tr, "create_tx", return_value={"signed": "tx"}),
                patch.object(
                    localnet_e2e.tr, "broadcast_tx_wait_async", AsyncMock(return_value=reply)
                ),
            ):
                wait_for_receipt.reset_mock()
                submission = asyncio.run(
                    runner.send_tx_with_broadcast_failover(
                        None,
                        SimpleNamespace(public_key="wallet"),
                        "currency",
                        "transfer",
                        {"amount": 1, "to": "recipient"},
                        preferred_index=0,
                        excluded_indices=None,
                        label="transfer",
                        chi=257,
                    )
                )
                self.assertIs(submitted, submission.submitted)
                self.assertEqual(admission, submission.admission)
                expected_finalized = submitted and admission != "rejected"
                self.assertIs(expected_finalized, submission.finalized)
                self.assertEqual(int(expected_finalized), wait_for_receipt.await_count)

    def test_recover_lagging_nodes_restarts_abci_unresponsive_node(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
        ]
        runner.restart_node_runtime = AsyncMock(
            return_value={"node": "node-1", "start": {"ready_height": 42}}
        )
        abci_attempts: dict[str, int] = {}

        async def fake_wait_for_height(_session, _rpc_url: str, _target_height: int, **_kwargs):
            return 42

        async def fake_wait_for_abci(_session, rpc_url: str, **_kwargs):
            abci_attempts[rpc_url] = abci_attempts.get(rpc_url, 0) + 1
            if rpc_url == "http://node-1" and abci_attempts[rpc_url] == 1:
                raise localnet_e2e.E2EError("ABCI query timed out")

        with (
            patch.object(localnet_e2e, "wait_for_height", side_effect=fake_wait_for_height),
            patch.object(
                localnet_e2e,
                "wait_for_abci_query_responsive",
                side_effect=fake_wait_for_abci,
            ),
        ):
            result = asyncio.run(
                runner.recover_lagging_nodes(None, target_height=42, timeout_seconds=7)
            )

        runner.restart_node_runtime.assert_awaited_once_with(
            None,
            runner.nodes[1],
            target_height=42,
        )
        self.assertTrue(result["before"]["node-0"]["ok"])
        self.assertFalse(result["before"]["node-1"]["ok"])
        self.assertTrue(result["after"]["node-1"]["abci_query_ready"])

    def test_node_report_snapshot_waits_for_height_convergence(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.network = {"chain_id": "test-chain", "nodes": []}
        lagging_report = {
            "ok": False,
            "checks": {
                "uniform_execution_mode": True,
                "all_nodes_report_xian_vm": True,
                "all_nodes_not_catching_up": True,
                "height_spread_within_tolerance": False,
            },
            "totals": {"height_spread": 3},
            "errors": [],
            "nodes": [
                {"moniker": "node-0", "height": 42, "catching_up": False},
                {"moniker": "node-1", "height": 39, "catching_up": False},
            ],
        }
        healthy_report = {
            **lagging_report,
            "ok": True,
            "checks": {
                **lagging_report["checks"],
                "height_spread_within_tolerance": True,
            },
            "totals": {"height_spread": 1},
            "nodes": [
                {"moniker": "node-0", "height": 43, "catching_up": False},
                {"moniker": "node-1", "height": 42, "catching_up": False},
            ],
        }

        with (
            patch.object(
                localnet_e2e,
                "collect_localnet_node_report",
                side_effect=[lagging_report, healthy_report],
            ) as collect_report,
            patch.object(localnet_e2e.asyncio, "sleep", AsyncMock()) as sleep,
        ):
            result = asyncio.run(runner.collect_node_report_snapshot(timeout_seconds=5.0))

        self.assertIs(healthy_report, result)
        self.assertEqual(2, collect_report.call_count)
        sleep.assert_awaited_once()

    def test_node_report_snapshot_does_not_poll_after_deadline(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.network = {"chain_id": "test-chain", "nodes": []}
        lagging_report = {
            "ok": False,
            "checks": {"height_spread_within_tolerance": False},
            "totals": {"height_spread": 3},
            "errors": [],
            "nodes": [
                {"moniker": "node-0", "height": 42, "catching_up": False},
                {"moniker": "node-1", "height": 39, "catching_up": False},
            ],
        }

        now = [100.0]

        async def advance_clock(delay: float) -> None:
            now[0] += delay

        with (
            patch.object(
                localnet_e2e,
                "collect_localnet_node_report",
                return_value=lagging_report,
            ) as collect_report,
            patch.object(
                localnet_e2e.asyncio,
                "sleep",
                AsyncMock(side_effect=advance_clock),
            ) as sleep,
            patch.object(localnet_e2e.time, "monotonic", side_effect=lambda: now[0]),
        ):
            with self.assertRaisesRegex(localnet_e2e.E2EError, '"height_spread": 3'):
                asyncio.run(runner.collect_node_report_snapshot(timeout_seconds=1.0))

        collect_report.assert_called_once()
        sleep.assert_awaited_once_with(1.0)

    def test_node_report_snapshot_reports_lagging_heights_after_timeout(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.network = {"chain_id": "test-chain", "nodes": []}
        lagging_report = {
            "ok": False,
            "checks": {
                "uniform_execution_mode": True,
                "all_nodes_report_xian_vm": True,
                "all_nodes_not_catching_up": True,
                "height_spread_within_tolerance": False,
            },
            "totals": {"height_spread": 3},
            "errors": [],
            "nodes": [
                {"moniker": "node-0", "height": 42, "catching_up": False},
                {"moniker": "node-1", "height": 39, "catching_up": False},
            ],
        }

        with patch.object(
            localnet_e2e,
            "collect_localnet_node_report",
            return_value=lagging_report,
        ) as collect_report:
            with self.assertRaisesRegex(
                localnet_e2e.E2EError,
                '"height_spread": 3',
            ):
                asyncio.run(runner.collect_node_report_snapshot(timeout_seconds=0.0))

        collect_report.assert_called_once()

    def test_governance_approval_can_use_custom_status_readers(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        send_labels = []
        status_reads = []

        class FakeClient:
            async def send_tx(self, contract, function, kwargs, **options):
                send_labels.append((contract, function, kwargs, options))
                return SimpleNamespace(
                    submitted=True,
                    admission="accepted",
                    finalized=True,
                    message=None,
                    tx_hash=f"tx-{function}-{len(send_labels)}",
                    mode="checktx",
                    nonce=len(send_labels),
                    chi_supplied=options["chi"],
                    receipt=SimpleNamespace(
                        success=True,
                        message="ok",
                        execution={"state": [], "events": [], "chi_used": 10},
                    ),
                )

            async def get_state(self, *_args, **_kwargs):
                raise AssertionError("custom proposal_count_reader should be used")

            async def call(self, *_args, **_kwargs):
                raise AssertionError("custom proposal_status_reader should be used")

        async def proposal_count_reader():
            return 7

        async def proposal_status_reader(proposal_id: int):
            status_reads.append(proposal_id)
            if len(status_reads) >= 4:
                return {"status": "executed"}
            return {"status": "pending"}

        result = asyncio.run(
            runner.approve_governance_proposal(
                FakeClient(),
                [("node1", FakeClient())],
                proposal_function="propose_contract_call",
                proposal_kwargs={"target_contract": "demo"},
                expected_final_status="executed",
                label_prefix="demo",
                proposal_count_reader=proposal_count_reader,
                proposal_status_reader=proposal_status_reader,
            )
        )

        self.assertEqual(7, result["proposal_id"])
        self.assertEqual("executed", result["proposal_final"]["status"])
        self.assertEqual(
            [("governance", "propose_contract_call"), ("governance", "vote")],
            [(contract, function) for contract, function, *_rest in send_labels],
        )
        self.assertEqual(["async", "async"], [options["mode"] for *_args, options in send_labels])

    def test_members_vote_approval_uses_async_broadcasts(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        send_labels = []
        vote_submitted = False

        class FakeClient:
            async def send_tx(self, contract, function, kwargs, **options):
                nonlocal vote_submitted
                send_labels.append((contract, function, kwargs, options))
                if function == "vote":
                    vote_submitted = True
                return SimpleNamespace(
                    submitted=True,
                    admission="accepted",
                    finalized=True,
                    message=None,
                    tx_hash=f"tx-{function}-{len(send_labels)}",
                    mode=options["mode"],
                    nonce=len(send_labels),
                    chi_supplied=options["chi"],
                    receipt=SimpleNamespace(
                        success=True,
                        message="ok",
                        execution={
                            "state": [],
                            "events": [
                                {
                                    "contract": "validators",
                                    "event": "ValidatorProposalSubmitted",
                                    "data_indexed": {"proposal_id": 11},
                                }
                            ]
                            if function == "propose_vote"
                            else [],
                            "chi_used": 10,
                        },
                    ),
                )

            async def get_state(self, contract, variable, *keys):
                if (contract, variable) == ("validators", "total_votes"):
                    return 11
                if (contract, variable) == ("validators", "votes"):
                    if vote_submitted:
                        return {"status": "approved"}
                    return {"status": "pending"}
                raise AssertionError((contract, variable, keys))

        result = asyncio.run(
            runner.approve_members_vote(
                FakeClient(),
                [("node1", FakeClient())],
                type_of_vote="add_member",
                arg="member-key",
                label_prefix="member",
            )
        )

        self.assertEqual(11, result["proposal_id"])
        self.assertEqual("approved", result["proposal_final"]["status"])
        self.assertEqual(
            [("validators", "propose_vote"), ("validators", "vote")],
            [(contract, function) for contract, function, *_rest in send_labels],
        )
        self.assertEqual(["async", "async"], [options["mode"] for *_args, options in send_labels])

    def test_members_vote_uses_receipt_id_and_waits_for_committed_state(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "1"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        state_reads = []
        counter_reads = []
        vote_ids = []

        class FakeClient:
            async def get_state(self, contract, variable, *keys):
                if variable == "total_votes":
                    counter_reads.append(variable)
                    return 0
                state_reads.append((contract, variable, keys))
                # Every node initially serves state from before the proposal's commit.
                if len(state_reads) <= 4:
                    return None
                return {"status": "approved" if vote_ids else "pending"}

        async def submit_tx(_client, _contract, function, kwargs, **_options):
            if function == "vote":
                vote_ids.append(kwargs["proposal_id"])
                return {}
            return {
                "tx_hash": "proposal-tx",
                "events": [
                    {
                        "contract": "other",
                        "event": "ValidatorProposalSubmitted",
                        "data_indexed": {"proposal_id": 99},
                    },
                    {
                        "contract": "validators",
                        "event": "ValidatorProposalSubmitted",
                        "data_indexed": {"proposal_id": 1},
                    },
                ],
            }

        runner.submit_tx = submit_tx
        result = asyncio.run(
            runner.approve_members_vote(
                FakeClient(),
                [(f"node{i}", FakeClient()) for i in range(1, 4)],
                type_of_vote="reward_change",
                arg=[0.6, 0.1, 0.1, 0.2],
                label_prefix="reward-split",
            )
        )

        self.assertEqual(1, result["proposal_id"])
        self.assertEqual("approved", result["proposal_final"]["status"])
        self.assertEqual([], counter_reads)
        self.assertEqual([1], vote_ids)
        self.assertGreater(len(state_reads), 4)
        self.assertTrue(all(read == ("validators", "votes", (1,)) for read in state_reads))

    def test_members_vote_rejects_missing_or_invalid_receipt_id(self) -> None:
        args = localnet_e2e.build_parser().parse_args([])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        for ids in ([], [0], [True], ["1"], [1, 2]):
            with self.subTest(ids=ids):
                runner.submit_tx = AsyncMock(
                    return_value={
                        "tx_hash": "proposal-tx",
                        "events": [
                            {
                                "contract": "validators",
                                "event": "ValidatorProposalSubmitted",
                                "data_indexed": {"proposal_id": proposal_id},
                            }
                            for proposal_id in ids
                        ],
                    }
                )
                client = SimpleNamespace(get_state=AsyncMock())
                with self.assertRaisesRegex(localnet_e2e.E2EError, "proposal-tx"):
                    asyncio.run(
                        runner.approve_members_vote(
                            client,
                            [],
                            type_of_vote="reward_change",
                            arg=[],
                            label_prefix="reward-split",
                        )
                    )
                client.get_state.assert_not_awaited()

    def test_members_vote_stops_when_fresh_reader_sees_approval(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)

        state = {
            "status": "pending",
            "yes": 0,
            "no": 0,
            "yes_weight": 0,
            "no_weight": 0,
            "voters": [],
        }
        send_labels = []

        class FakeClient:
            def __init__(self, name: str, *, stale_after_approval: bool = False):
                self.name = name
                self.stale_after_approval = stale_after_approval
                self.policy_reads = 0

            async def get_state(self, contract, variable, *keys):
                if (contract, variable) == ("validators", "total_votes"):
                    return 4
                if (contract, variable) == ("validators", "config"):
                    self.policy_reads += 1
                    if self.stale_after_approval and self.policy_reads == 1:
                        return "manual"
                    return "auto_top_n"
                if (contract, variable) != ("validators", "votes"):
                    raise AssertionError((contract, variable, keys))
                if self.stale_after_approval and state["status"] == "approved":
                    return {
                        **copy.deepcopy(state),
                        "status": "pending",
                        "yes": 3,
                        "yes_weight": 30,
                        "voters": ["node0", "node1", "node2"],
                    }
                return copy.deepcopy(state)

        proposer = FakeClient("node0", stale_after_approval=True)
        voters = [FakeClient(f"node{index}") for index in range(1, 5)]

        async def fake_submit_tx(
            client,
            contract,
            function,
            kwargs,
            *,
            label,
            chi,
            mode=None,
        ):
            self.assertEqual("validators", contract)
            self.assertEqual(localnet_e2e.GOVERNANCE_TX_CHI, chi)
            self.assertEqual("async", mode)
            send_labels.append(label)
            if function == "propose_vote":
                state.update(
                    {
                        "status": "pending",
                        "yes": 1,
                        "yes_weight": 10,
                        "voters": [client.name],
                    }
                )
            elif function == "vote":
                state["yes"] += 1
                state["yes_weight"] += 10 if client.name != "node3" else 12
                state["voters"].append(client.name)
                if state["yes"] == 4:
                    state["status"] = "approved"
            else:
                raise AssertionError(function)
            return {
                "label": label,
                "kwargs": kwargs,
                "events": [
                    {
                        "contract": "validators",
                        "event": "ValidatorProposalSubmitted",
                        "data_indexed": {"proposal_id": 4},
                    }
                ]
                if function == "propose_vote"
                else [],
            }

        runner.submit_tx = fake_submit_tx

        result = asyncio.run(
            runner.approve_members_vote(
                proposer,
                [(voter.name, voter) for voter in voters],
                type_of_vote="update_policy",
                arg={"selection_mode": "auto_top_n"},
                label_prefix="auto-top-n-policy",
            )
        )

        self.assertEqual("approved", result["proposal_final"]["status"])
        self.assertGreaterEqual(proposer.policy_reads, 2)
        self.assertEqual(3, len(result["vote_receipts"]))
        self.assertEqual(
            [
                "auto-top-n-policy-propose",
                "auto-top-n-policy-vote-1-node1",
                "auto-top-n-policy-vote-2-node2",
                "auto-top-n-policy-vote-3-node3",
            ],
            send_labels,
        )

    def test_uniform_state_wait_requires_stable_nodes_before_retry(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
        ]
        runner.stabilize_nodes = AsyncMock(
            return_value={"recovery": {"lagging": [], "restarts": []}}
        )

        with patch.object(
            localnet_e2e,
            "wait_for_uniform_node_state",
            AsyncMock(
                side_effect=[
                    localnet_e2e.E2EError("node-1 timed out"),
                    {"node-0": "ready", "node-1": "ready"},
                ]
            ),
        ) as wait_for_state:
            result = asyncio.run(
                runner.wait_for_uniform_node_state(
                    None,
                    runner.nodes,
                    contract="con_demo",
                    variable="value",
                    expected="ready",
                    label="demo state",
                    timeout_seconds=10,
                )
            )

        self.assertEqual({"node-0": "ready", "node-1": "ready"}, result)
        runner.stabilize_nodes.assert_awaited_once_with(
            None,
            reason="while waiting for demo state",
            timeout_seconds=10.0,
            advance_blocks=1,
        )
        self.assertEqual(2, wait_for_state.await_count)

    def test_uniform_state_wait_extends_deadline_after_stability_wait(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
        ]
        now = 0.0

        async def stabilize(*_args, **_kwargs):
            nonlocal now
            now = 11.0
            return {"recovery": {"lagging": [], "restarts": []}}

        runner.stabilize_nodes = AsyncMock(side_effect=stabilize)

        with (
            patch.object(localnet_e2e.time, "monotonic", side_effect=lambda: now),
            patch.object(
                localnet_e2e,
                "wait_for_uniform_node_state",
                AsyncMock(
                    side_effect=[
                        localnet_e2e.E2EError("node-1 timed out"),
                        {"node-0": "ready", "node-1": "ready"},
                    ]
                ),
            ) as wait_for_state,
        ):
            result = asyncio.run(
                runner.wait_for_uniform_node_state(
                    None,
                    runner.nodes,
                    contract="con_demo",
                    variable="value",
                    expected="ready",
                    label="demo state",
                    timeout_seconds=10,
                )
            )

        self.assertEqual({"node-0": "ready", "node-1": "ready"}, result)
        runner.stabilize_nodes.assert_awaited_once()
        self.assertEqual(2, wait_for_state.await_count)

    def test_fund_wallets_uses_broadcast_failover(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [self._node(0, "http://node-0")]
        runner.founder_wallet = SimpleNamespace(public_key="founder")
        runner.network = {"chain_id": "test-chain"}
        runner.stabilize_nodes = AsyncMock(return_value={"recovery": {"restarts": []}})
        runner.wait_for_uniform_node_state = AsyncMock(return_value={"node-0": "3000"})
        runner.send_tx_with_broadcast_failover = AsyncMock(
            return_value=SimpleNamespace(
                submitted=True,
                admission="accepted",
                finalized=True,
                message=None,
                tx_hash="tx-hash",
                mode="checktx-failover",
                nonce=1,
                chi_supplied=257,
                receipt=SimpleNamespace(
                    success=True,
                    message="ok",
                    execution={"state": [], "events": [], "chi_used": 10},
                ),
            )
        )
        wallet = SimpleNamespace(public_key="wallet-0")

        with patch.object(localnet_e2e, "fetch_abci_query", AsyncMock(return_value="0")):
            receipts = asyncio.run(runner.fund_wallets(None, [wallet], amount=3_000))

        self.assertEqual(1, len(receipts))
        runner.send_tx_with_broadcast_failover.assert_awaited_once_with(
            None,
            runner.founder_wallet,
            "currency",
            "transfer",
            {"amount": 3000, "to": "wallet-0"},
            preferred_index=0,
            excluded_indices=None,
            label="fund wallet-0 (+3000)",
            timeout_seconds=30.0,
        )

    def test_fund_wallets_uses_fixed_decimal_for_fractional_topup(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.nodes = [self._node(0, "http://node-0")]
        runner.founder_wallet = SimpleNamespace(public_key="founder")
        runner.network = {"chain_id": "test-chain"}
        runner.stabilize_nodes = AsyncMock(return_value={"recovery": {"restarts": []}})
        runner.wait_for_uniform_node_state = AsyncMock(return_value={"node-0": "3"})
        runner.send_tx_with_broadcast_failover = AsyncMock(
            return_value=SimpleNamespace(
                submitted=True,
                admission="accepted",
                finalized=True,
                message=None,
                tx_hash="tx-hash",
                mode="checktx-failover",
                nonce=1,
                chi_supplied=257,
                receipt=SimpleNamespace(
                    success=True,
                    message="ok",
                    execution={"state": [], "events": [], "chi_used": 10},
                ),
            )
        )
        wallet = SimpleNamespace(public_key="wallet-0")

        with patch.object(
            localnet_e2e,
            "fetch_abci_query",
            AsyncMock(return_value={"__fixed__": "0.5"}),
        ):
            receipts = asyncio.run(runner.fund_wallets(None, [wallet], amount=3))

        self.assertEqual(1, len(receipts))
        call = runner.send_tx_with_broadcast_failover.await_args
        self.assertIsNotNone(call)
        kwargs = call.args[4]
        self.assertIsInstance(kwargs["amount"], localnet_e2e.ContractingDecimal)
        self.assertEqual("2.5", str(kwargs["amount"]))
        self.assertEqual("wallet-0", kwargs["to"])
        self.assertEqual("fund wallet-0 (+2.5)", call.kwargs["label"])

    def test_submit_contract_with_broadcast_failover_uses_submission_contract(self) -> None:
        args = localnet_e2e.build_parser().parse_args(["--rpc-timeout-seconds", "30"])
        with tempfile.TemporaryDirectory() as tmpdir:
            args.resume_dir = tmpdir
            runner = localnet_e2e.E2ERunner(args)
        runner.send_tx_with_broadcast_failover = AsyncMock(return_value="submission")
        wallet = SimpleNamespace(public_key="wallet-0")

        result = asyncio.run(
            runner.submit_contract_with_broadcast_failover(
                None,
                wallet,
                name="con_demo",
                code="counter = Variable()\n",
                args={"owner": "wallet-0"},
                preferred_index=2,
                excluded_indices={0},
                chi=123,
                label="deploy-demo",
                timeout_seconds=45,
            )
        )

        self.assertEqual("submission", result)
        runner.send_tx_with_broadcast_failover.assert_awaited_once_with(
            None,
            wallet,
            "submission",
            "submit_contract",
            {
                "name": "con_demo",
                "code": "counter = Variable()\n",
                "constructor_args": {"owner": "wallet-0"},
            },
            preferred_index=2,
            excluded_indices={0},
            chi=123,
            label="deploy-demo",
            timeout_seconds=45,
        )

    def test_find_matching_log_lines_keeps_tail_matches(self) -> None:
        text = "\n".join(
            [
                "INFO startup",
                "DEBUG stage=execute_tx tx=1",
                "DEBUG unrelated",
                "DEBUG stage=execute_tx tx=2",
                "TRACE stage=finalize_tx_result tx=2",
            ]
        )

        matches = localnet_e2e.find_matching_log_lines(
            text,
            lambda line: "stage=execute_tx" in line,
            limit=1,
        )

        self.assertEqual(["DEBUG stage=execute_tx tx=2"], matches)

    def test_wait_for_log_matches_waits_until_every_node_has_a_match(self) -> None:
        nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
        ]
        observed = [
            {"node-0": ["DEBUG stage=execute_tx"], "node-1": []},
            {
                "node-0": ["DEBUG stage=execute_tx"],
                "node-1": ["DEBUG stage=execute_tx"],
            },
        ]

        with patch.object(
            localnet_e2e,
            "collect_log_matches",
            side_effect=lambda *_args, **_kwargs: observed.pop(0),
        ):
            matches = asyncio.run(
                localnet_e2e.wait_for_log_matches(
                    nodes,
                    {},
                    lambda _line: True,
                    label="DEBUG stage=execute_tx",
                    timeout_seconds=1.0,
                    poll_interval_seconds=0.0,
                )
            )

        self.assertEqual(["DEBUG stage=execute_tx"], matches["node-1"])

    def test_wait_for_log_matches_reports_missing_nodes(self) -> None:
        nodes = [
            self._node(0, "http://node-0"),
            self._node(1, "http://node-1"),
        ]

        with (
            patch.object(
                localnet_e2e,
                "collect_log_matches",
                return_value={"node-0": ["TRACE stage=finalize_tx_result"], "node-1": []},
            ),
            self.assertRaisesRegex(localnet_e2e.E2EError, "node-1"),
        ):
            asyncio.run(
                localnet_e2e.wait_for_log_matches(
                    nodes,
                    {},
                    lambda _line: True,
                    label="TRACE stage=finalize_tx_result",
                    timeout_seconds=0.0,
                    poll_interval_seconds=0.0,
                )
            )


if __name__ == "__main__":
    unittest.main()
