"""The release units from xian-meta/release-units.json and the files that change them."""

import json
from dataclasses import dataclass
from pathlib import Path

META = Path(__file__).resolve().parents[2] / "xian-meta"
CATALOG = META / "release-units.json"


@dataclass(frozen=True)
class ReleaseUnit:
    key: str
    repo: str
    tag_prefix: str
    workflow: str
    pypi: str | None = None
    pypi_environment: str | None = None
    npm: tuple[str, ...] = ()
    after_units: tuple[str, ...] = ()
    include_prefixes: tuple[str, ...] = ()
    exclude_prefixes: tuple[str, ...] = ()
    trigger_units: tuple[str, ...] = ()

    @property
    def display_name(self) -> str:
        return self.pypi or self.key

    @property
    def packages(self) -> tuple[str, ...]:
        return ((self.pypi,) if self.pypi else ()) + self.npm


def _unshipped(*roots: str) -> tuple[str, ...]:
    """Files that no built Python package contains. READMEs are left out for every unit."""
    names = (
        ".github",
        "AGENTS.md",
        "CHANGELOG.md",
        "docs",
        "release-manifest.json",
        "tests",
        "uv.lock",
    )
    return tuple(f"{root}{name}" for root in roots or ("",) for name in names)


# Units whose releases follow other files than those of a Python package.
RULES = {
    "xian-contracting": {"exclude_prefixes": ("packages/", *_unshipped())},
    "xian-linter": {"trigger_units": ("xian-compiler-core", "xian-vm-core")},
    "xian-js": {"exclude_prefixes": (".github/", "CHANGELOG.md", "docs/")},
    "xian-wallet-browser": {"exclude_prefixes": ("CHANGELOG.md",), "trigger_units": ("xian-js",)},
    "xian-stack": {
        "exclude_prefixes": (
            "CHANGELOG.md",
            "docs/",
            "scripts/release_apps.py",
            "scripts/release_catalog.py",
            "scripts/release_changelog.py",
            "scripts/release_inputs.py",
            "scripts/release_orchestrator.py",
            "scripts/release_publish.py",
            "scripts/release_rehearsal.py",
            "scripts/trusted_publishers.py",
            "tests/",
        ),
    },
}


def _unit(entry: dict) -> ReleaseUnit:
    paths = tuple(entry.get("paths", ()))
    pypi = entry.get("pypi", {})
    folders = [path for path in paths if path.endswith("/")]
    return ReleaseUnit(
        key=entry["name"],
        repo=entry["repo"],
        tag_prefix=entry["tag_prefix"],
        workflow=entry["workflow"],
        pypi=pypi.get("project"),
        pypi_environment=pypi.get("environment"),
        npm=tuple(entry.get("npm", ())),
        after_units=tuple(entry.get("after", ())),
        include_prefixes=paths,
        **{"exclude_prefixes": _unshipped(*folders), **RULES.get(entry["name"], {})},
    )


_DATA = json.loads(CATALOG.read_text())

# Core units in release order. The orchestrator tags them.
UNITS = {entry["name"]: _unit(entry) for entry in _DATA["core"]}

# Released from their own repositories. The plan lists them, and their owner tags them.
APPS = {entry["name"]: _unit(entry) for entry in _DATA["apps"]}

# These follow package releases without a release of their own.
CONSUMERS = tuple(_DATA["consumers"])
