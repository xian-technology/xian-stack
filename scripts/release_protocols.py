"""Check that a release build implements exactly the released protocols.

vm-core's protocol table decides which consensus protocols a build can run. A
build compiled with the `test-protocols` cargo feature adds a test protocol for
the upgrade E2E; such a build must never ship. Both release images check their
engine: the integrated image its `xian_vm_core` wheel, the native validator
image the `xian-replay --version` output.

    python3 release_protocols.py python
    python3 release_protocols.py native VERSION_TEXT_FILE   (- for stdin)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# The protocols a release of this stack ships. Adding a protocol to vm-core's
# release table means adding it here; xian-meta's parity check compares both.
RELEASE_PROTOCOLS = [1]

NATIVE_LIST = re.compile(r'"?(supported|test)_protocols"?\s*[:=]\s*\[([0-9,\s]*)\]')


def check_protocols(supported: list[int], test: list[int]) -> list[int]:
    if test:
        raise ValueError(
            f"this build includes test protocols {test}; "
            "release builds must not enable the test-protocols feature"
        )
    if supported != RELEASE_PROTOCOLS:
        raise ValueError(
            f"this build supports protocols {supported}; this release ships {RELEASE_PROTOCOLS}"
        )
    return supported


def check_runtime_info(info: dict) -> list[int]:
    """Check `xian_vm_core.runtime_info()`."""
    return check_protocols(info["supported_protocols"], info["test_protocols"])


def check_native_version(text: str) -> list[int]:
    """Check the protocol lists printed by `xian-replay --version`."""
    found: dict[str, list[int]] = {}
    for name, body in NATIVE_LIST.findall(text):
        if name in found:
            raise ValueError(f"xian-replay --version lists {name}_protocols more than once")
        found[name] = [int(number) for number in re.findall(r"\d+", body)]
    if "supported" not in found:
        raise ValueError("xian-replay --version does not list supported_protocols")
    return check_protocols(found["supported"], found.get("test", []))


def main(argv: list[str]) -> int:
    try:
        match argv:
            case ["python"]:
                import xian_vm_core

                check_runtime_info(xian_vm_core.runtime_info())
            case ["native", source]:
                text = sys.stdin.read() if source == "-" else Path(source).read_text()
                check_native_version(text)
            case _:
                print(__doc__, file=sys.stderr)
                return 2
    except ValueError as error:
        print(f"release protocol check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
