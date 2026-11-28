import base64
import binascii
import sys
from hashlib import sha256
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))


def test_match_receipts_to_exact_submitted_bytes():
    from account_benchmark import committed_ids

    assert committed_ids({"block": {"data": {"txs": None}}}, {"txs_results": None}) == []
    raw = b"616263"
    block = {"block": {"data": {"txs": [base64.b64encode(raw).decode()]}}}
    assert committed_ids(block, {"txs_results": [{"code": 0}]}) == [
        (sha256(raw).hexdigest().upper(), 0)
    ]
    with pytest.raises(binascii.Error):
        committed_ids({"block": {"data": {"txs": ["!!AAAA"]}}}, {"txs_results": [{"code": 0}]})
    with pytest.raises(ValueError, match="receipt count"):
        committed_ids(block, {"txs_results": []})


def test_commit_requires_full_size_votes_from_a_distinct_supermajority():
    from account_benchmark import commit_vote_size

    def vote(validator, size):
        return {
            "block_id_flag": 2,
            "validator_address": validator,
            "signature": base64.b64encode(bytes(size)).decode(),
        }

    votes = [vote(str(i), 3309) for i in range(3)]
    assert commit_vote_size(votes, "ml_dsa_65") == 3309
    with pytest.raises(ValueError, match="quorum"):
        commit_vote_size(votes[:2] + [votes[0]], "ml_dsa_65")
    with pytest.raises(ValueError, match="signature"):
        commit_vote_size([*votes[:2], vote("3", 64)], "ml_dsa_65")


def test_migration_rehearsal_detects_legacy_admission():
    from account_benchmark import require_rejected

    require_rejected({"code": 1})
    with pytest.raises(ValueError, match="legacy"):
        require_rejected({"code": 0})


def test_migration_benchmark_roots_records_in_a_version_one_genesis(tmp_path, monkeypatch):
    import xian.genesis_builder
    from account_benchmark import prepare
    from account_benchmark_network import fixture_genesis

    wallets, records, recipient, *_ = prepare("hybrid", 1, 1)

    class Captured(Exception):
        pass

    def capture(**kwargs):
        assert kwargs["account_policy"] == {
            "version": 1,
            "transition_chi": 1000,
            "enrollment_open": True,
        }
        sender = wallets[0].public_key
        assert set(kwargs["account_records"]) == {sender, recipient}
        assert kwargs["account_records"] == records
        raise Captured()

    monkeypatch.setattr(xian.genesis_builder, "build_local_network_genesis", capture)
    with pytest.raises(Captured):
        fixture_genesis(tmp_path, "ed25519", wallets, records)


def test_strict_benchmark_recipient_can_spend_received_funds():
    from account_benchmark import prepare
    from xian_accounts.hybrid import AccountRecord

    _, records, recipient, *_ = prepare("hybrid", 1, 1, strict=True)
    assert AccountRecord.from_dict(records[recipient]).epoch == 0
