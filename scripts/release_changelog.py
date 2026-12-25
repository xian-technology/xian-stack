"""The CHANGELOG.md of each release unit. xian-meta/scripts/changelog.py holds its format."""

import datetime
import sys
from pathlib import Path

from release_catalog import META, ReleaseUnit

sys.path.append(str(META / "scripts"))
import changelog  # noqa: E402


def path(unit: ReleaseUnit, root: Path) -> Path:
    return root / changelog.location(unit.include_prefixes)


def read(unit: ReleaseUnit, root: Path) -> str:
    """The text of the changelog. A missing file has no entries."""
    file = path(unit, root)
    return file.read_text() if file.is_file() else f"## {changelog.UNRELEASED}\n"


def level(unit: ReleaseUnit, root: Path, latest: str) -> str | None:
    return changelog.level(read(unit, root), latest)


def newest(unit: ReleaseUnit, root: Path) -> str | None:
    return changelog.newest(read(unit, root))


def _released(text: str, version: str) -> str:
    if "-" in version:
        # A prerelease shows its entries, but the stable release dates them.
        changelog.notes(text, version)
        return text
    return changelog.release(text, version, datetime.date.today().isoformat())


def problem(unit: ReleaseUnit, root: Path, version: str) -> str | None:
    """Why `version` has no release notes yet."""
    try:
        _released(read(unit, root), version)
    except changelog.ChangelogError as error:
        return f"{path(unit, Path())}: {error}"
    return None


def roll(unit: ReleaseUnit, root: Path, version: str) -> set[Path]:
    """Date the entries of `version`. Returns the changed file."""
    before = read(unit, root)
    after = _released(before, version)
    if after == before:
        return set()
    path(unit, root).write_text(after)
    return {path(unit, root)}
