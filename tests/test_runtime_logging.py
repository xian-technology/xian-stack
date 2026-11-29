from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


def test_service_formatter_is_utc_single_line_and_context_is_structured():
    from runtime_logging import ServiceFormatter

    record = logging.LogRecord("worker", logging.WARNING, "", 0, "bad\nmessage", (), None)
    record.created = 0
    record.context = {"route": "/v1/{id}", "reason": "bad\rinput"}
    line = ServiceFormatter("runtime").format(record)
    assert line.startswith("1970-01-01T00:00:00.000Z | WARNING | runtime/worker | ")
    assert "\n" not in line and "\r" not in line
    assert "route=/v1/{id}" in line
    assert "reason=bad\\rinput" in line


def test_formatter_bounds_context_and_never_renders_arbitrary_objects():
    from runtime_logging import ServiceFormatter

    class Dangerous:
        def __str__(self):
            raise AssertionError("must not call arbitrary str")

        def __repr__(self):
            raise AssertionError("must not call arbitrary repr")

    record = logging.LogRecord("worker", logging.ERROR, "", 0, "%999999999s", (Dangerous(),), None)
    record.context = {"reason": "x" * 2_000_000, "password": "secret", "request_id": Dangerous()}
    line = ServiceFormatter("test").format(record)
    assert len(line) < 1500
    assert "secret" not in line and "password" not in line
    assert "request_id=<unsupported>" in line
