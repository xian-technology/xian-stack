"""Checkouts and generated files of the services beside the node."""

import os
import tempfile
from pathlib import Path

STACK_DIR = Path(__file__).resolve().parents[2]


def write_whole(path: Path, text: str) -> None:
    """Create an owner-only file with all of its content, or none at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as file:
        pending = Path(file.name)
        try:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def resolve_repo_dir(
    name: str,
    env_var: str,
    *,
    env: dict[str, str] | None = None,
) -> Path:
    source_env = os.environ if env is None else env
    explicit = source_env.get(env_var)
    if explicit:
        return Path(explicit).expanduser().resolve()
    return (STACK_DIR.parent / name).resolve()
