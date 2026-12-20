"""Public JSON control requests must use native localnet operations."""

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backend


def request(tmp_path, command, **options):
    source = tmp_path / "request.json"
    source.write_text(json.dumps({"schema_version": 1, "command": command, "options": options}))
    return backend.main(["--request-json", str(source)])


def test_native_request(tmp_path, capsys):
    with patch.object(backend, "backend_malachite_localnet", return_value={"nodes": 3}) as run:
        assert request(tmp_path, "malachite-localnet-init", nodes=3) == 0
    assert run.call_args.args[0].nodes == 3
    assert json.loads(capsys.readouterr().out) == {"nodes": 3}


@pytest.mark.parametrize(
    "command, options",
    [
        ("localnet-init", {"unknown": True}),
        ("malachite-localnet-init", {"unknown": True}),
        ("malachite-localnet-init", {"nodes": True}),
        ("localnet-e2e", {"suite": "unknown"}),
    ],
)
def test_rejects_invalid_requests(tmp_path, command, options):
    with pytest.raises(
        ValueError, match="command is not supported" if command == "localnet-init" else "."
    ):
        request(tmp_path, command, **options)
