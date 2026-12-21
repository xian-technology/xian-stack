from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from genesis_fee_policy import genesis_fee_policy  # noqa: E402


def test_only_set_fields_enter_the_policy():
    assert genesis_fee_policy({}) == {}
    assert genesis_fee_policy({"XIAN_MAX_TX_CHI": "  "}) == {}
    assert genesis_fee_policy(
        {
            "XIAN_TX_FEE_MODE": " free_metered ",
            "XIAN_MAX_TX_CHI": "200000",
            "XIAN_MAX_BLOCK_CHI": " 3000000",
            "UNRELATED": "1",
        }
    ) == {"tx_fee_mode": "free_metered", "max_tx_chi": 200_000, "max_block_chi": 3_000_000}


@pytest.mark.parametrize(
    ("environment", "message"),
    [
        ({"XIAN_TX_FEE_MODE": "free"}, "XIAN_TX_FEE_MODE must be one of"),
        ({"XIAN_MAX_TX_CHI": "0"}, "XIAN_MAX_TX_CHI must be a positive integer"),
        ({"XIAN_MAX_BLOCK_CHI": "1.5"}, "XIAN_MAX_BLOCK_CHI must be a positive integer"),
    ],
)
def test_invalid_values_are_refused(environment, message):
    with pytest.raises(ValueError, match=message):
        genesis_fee_policy(environment)
