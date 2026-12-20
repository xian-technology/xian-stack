"""The controller, transferred bytes and native image must agree."""

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import validator_operator as operator


@pytest.mark.parametrize("validator", [True, False])
def test_operator_bundle_preserves_config_pin_and_omits_unused_secrets(tmp_path, validator):
    config = {"network_key": "network.key"}
    names = {"network.key", "peer-tls.key", "genesis.json", "node.json"}
    if validator:
        names.add("validator.key")
        config["validator_key"] = "validator.key"
    for name in names | {"validator.key", "founder.key", "validator.key.signing.redb"}:
        (tmp_path / name).write_bytes(b"fixture")
    raw = (json.dumps(config, indent=2) + "\n").encode()
    (tmp_path / "node.json").write_bytes(raw)
    with tarfile.open(fileobj=io.BytesIO(operator.transfer(tmp_path))) as bundle:
        assert set(bundle.getnames()) == names
        assert bundle.extractfile("node.json").read() == raw
        assert all(entry.mode == 0o600 for entry in bundle)


@pytest.mark.parametrize(
    "field",
    ["genesis_sha256", "config_sha256", "peer_id", "chain_id", "peer_tls_pin", "validator_address"],
)
def test_operator_rejects_identity_or_pin_drift(field):
    digest = hashlib.sha256(b"bytes").hexdigest()
    identity = dict(chain_id="a", peer_id="b", peer_tls_pin="c", validator_address=None)
    pins = dict(config_sha256=digest, genesis_sha256=digest)
    approved = identity | pins
    operator.compare(approved, pins, identity)
    with pytest.raises(ValueError, match=field):
        operator.compare(approved | {field: "changed"}, pins, identity)
