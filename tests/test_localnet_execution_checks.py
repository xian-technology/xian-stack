from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from localnet_e2e_support import E2EError
from localnet_execution_checks import pending_nonce_total

# The node refuses a second payment for an already-pending sender and nonce,
# so only the gap (nonce 7) and the lower nonce (0) stay pending.
AMOUNTS = {"higher": 1, "lower": 70}


def committed(height, index):
    return {"height": str(height), "index": index}


@pytest.mark.parametrize(
    ("receipts", "total"),
    [
        # A proposer that saw both pending payments orders them by nonce.
        ({"higher": committed(9, 1), "lower": committed(9, 0)}, 71),
        ({"higher": committed(100, 0), "lower": committed(99, 5)}, 71),
        ({"higher": committed(9, 0), "lower": committed(8, 3)}, 71),
        # A proposer that saw only the gap commits it and supersedes the lower nonce.
        ({"higher": committed(9, 0), "lower": None}, 1),
    ],
)
def test_pending_payments_execute_once_in_nonce_order(receipts, total):
    assert pending_nonce_total(receipts, AMOUNTS) == total


@pytest.mark.parametrize(
    "receipts",
    [
        {"higher": None, "lower": committed(9, 0)},
        {"higher": None, "lower": None},
        {"higher": committed(9, 0), "lower": committed(9, 1)},
        {"higher": committed(8, 0), "lower": committed(9, 0)},
    ],
)
def test_pending_payments_reject_missing_gaps_and_reversed_nonces(receipts):
    with pytest.raises(E2EError):
        pending_nonce_total(receipts, AMOUNTS)
