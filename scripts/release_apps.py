"""Look up which package versions are live on PyPI and npm."""

from urllib.error import HTTPError
from urllib.request import urlopen


def published(name: str, version: str) -> bool:
    """A missing version is not live yet. Any other registry error is raised."""
    url = (
        f"https://registry.npmjs.org/{name}/{version}"
        if name.startswith("@")
        else f"https://pypi.org/pypi/{name}/{version}/json"
    )
    try:
        with urlopen(url, timeout=20):
            return True
    except HTTPError as error:
        if error.code == 404:
            return False
        raise
