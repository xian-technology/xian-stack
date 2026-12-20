from __future__ import annotations

import asyncio
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

MODULE_PATH = Path(__file__).absolute().parents[1] / "scripts" / "localnet-e2e.py"
sys.path.insert(0, str(MODULE_PATH.parent))

if "localnet_e2e" in sys.modules:
    localnet_e2e = sys.modules["localnet_e2e"]
else:
    SPEC = importlib.util.spec_from_file_location("localnet_e2e", MODULE_PATH)
    if SPEC is None or SPEC.loader is None:
        raise RuntimeError(f"unable to load {MODULE_PATH}")
    localnet_e2e = importlib.util.module_from_spec(SPEC)
    sys.modules[SPEC.name] = localnet_e2e
    SPEC.loader.exec_module(localnet_e2e)


class LocalnetBlockOrderingPhaseTests(unittest.TestCase):
    def test_full_suite_measures_idle_cadence_before_contract_workloads(self):
        names = localnet_e2e.E2ERunner.phase_names()
        self.assertLess(names.index("02-xian-py-smoke"), names.index("02-block-cadence"))
        self.assertLess(names.index("02-block-cadence"), names.index("03-contract-orchestration"))
        import localnet_malachite_e2e as native

        runner = object.__new__(localnet_e2e.E2ERunner)
        runner.nodes = [object()] * 5
        runner.await_validator_heights = AsyncMock()

        async def committed_block(session, node, method, *, height):
            self.assertEqual(method, "block")
            return {
                "block": {
                    "header": {"time": f"2026-01-01T00:00:{height:02d}Z"},
                    "data": {"txs": []},
                }
            }

        session = object()
        with (
            patch.object(native, "height", AsyncMock(return_value=4)),
            patch.object(native, "rpc", committed_block),
            patch.object(native, "agreement", AsyncMock(return_value={"ok": True})),
        ):
            result = asyncio.run(runner.block_cadence_phase(session))
        runner.await_validator_heights.assert_awaited_once_with(session, 9)
        self.assertEqual(
            result["idle_headers"], [{"height": h, "delta_nanos": 10**9} for h in range(5, 10)]
        )

    def test_block_ordering_phase_is_part_of_five_node_e2e_sequence(self) -> None:
        phase_names = localnet_e2e.E2ERunner.phase_names()
        index = phase_names.index("16-block-ordering")

        self.assertEqual("15-native-xian-matrict", phase_names[index - 1])
        self.assertEqual("17-chaos-convergence", phase_names[index + 1])
        self.assertTrue(hasattr(localnet_e2e.E2ERunner, "block_ordering_phase"))

    def test_e2e_registry_has_no_parallel_executor_phases(self) -> None:
        phase_names = localnet_e2e.E2ERunner.phase_names()

        self.assertNotIn("16-parallel-execution", phase_names)
        self.assertNotIn("22-mixed-execution", phase_names)


if __name__ == "__main__":
    unittest.main()
