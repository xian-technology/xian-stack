from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

INTENTKIT_OPENING_AMOUNT = Decimal("1.5")


class E2EError(RuntimeError):
    pass


def finalized_receipt(submission):
    """Return execution evidence only for a finalized SDK submission."""
    return submission.receipt if submission.finalized else None


def submission_refused(submission) -> bool:
    return submission.submitted is False or submission.admission == "rejected"


def submission_error_context(submission) -> str:
    parts = []
    if submission.message:
        parts.append(f"message={submission.message!r}")
    if submission.response:
        parts.append(
            "response=" + json.dumps(submission.response, sort_keys=True, default=str)[:500]
        )
    return " (" + ", ".join(parts) + ")" if parts else ""


def require_successful_execution(
    submission, label: str, *, error: type[RuntimeError] = E2EError
) -> None:
    receipt = finalized_receipt(submission)
    if receipt is not None:
        if receipt.success is not True:
            raise error(f"{label}: transaction failed during execution: {receipt.message}")
        return
    if submission.admission == "rejected":
        raise error(f"{label}: CheckTx rejected{submission_error_context(submission)}")
    if submission.submitted is False:
        raise error(f"{label}: transaction was not submitted{submission_error_context(submission)}")
    raise error(f"{label}: finalized receipt missing")


def phase_outcome(ok: bool, details: dict[str, Any]) -> dict[str, str]:
    if not ok:
        return {"status": "failed"}
    if details.get("skipped"):
        return {"status": "skipped", "skip_reason": details.get("reason", "unspecified")}
    return {"status": "passed"}


def decode_state_response(response: dict[str, Any]) -> Any:
    """Decode the typed ABCI /get value without guessing its type from text."""
    from xian_runtime_types.encoding import decode, decode_wire_numbers

    kind = response.get("info")
    raw = base64.b64decode(response.get("value") or "").decode()
    if not kind and raw in ("", "\x00"):
        return None
    if kind == "str":
        return raw
    if kind == "bool" and raw in {"True", "False"}:
        return raw == "True"
    if kind == "int":
        integer = int(raw)
        if str(integer) == raw and integer.bit_length() <= 512:
            return integer
    if kind == "decimal":
        return decode_wire_numbers({"__fixed__": raw})
    if kind in {"list", "dict"}:
        return decode(raw, vm_profile="xian_vm_v2")
    raise E2EError(f"Invalid state response of type {kind!r}: {raw!r}")


def normalize_value(value: Any) -> Any:
    from xian_runtime_types.encoding import normalize_wire_numbers
    from xian_runtime_types.set_codec import is_wrapper_set
    from xian_runtime_types.time import Datetime, Timedelta

    if isinstance(value, Decimal):
        return str(value)
    if value.__class__.__name__ == "ContractingDecimal":
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if is_wrapper_set(value) or isinstance(value, (bytes, bytearray, Datetime, Timedelta)):
        return normalize_wire_numbers(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): normalize_value(value[key])
            for key in sorted(value, key=lambda item: str(item))
        }
    if isinstance(value, tuple):
        return [normalize_value(item) for item in value]
    if isinstance(value, list):
        return [normalize_value(item) for item in value]
    return value


def deadline_value(*, seconds_from_now: int) -> dict[str, list[int]]:
    """Return a UTC deadline in the time format of the contract VM."""
    future = datetime.now(UTC) + timedelta(seconds=seconds_from_now)
    return {
        "__time__": [
            future.year,
            future.month,
            future.day,
            future.hour,
            future.minute,
            future.second,
            future.microsecond,
        ]
    }


def parse_json_stdout(stdout: str, *, label: str) -> Any:
    stripped = stdout.strip()
    if not stripped:
        raise E2EError(f"{label} did not return JSON")
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for start in reversed([index for index, char in enumerate(stripped) if char == "{"]):
        try:
            payload, end = decoder.raw_decode(stripped[start:])
        except json.JSONDecodeError:
            continue
        if stripped[start + end :].strip():
            continue
        return payload
    raise E2EError(f"{label} did not return JSON: {stripped[-1000:]}")


def write_private_json(path: Path, payload: dict[str, Any]) -> None:
    serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(serialized)


def short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]
