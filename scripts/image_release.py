#!/usr/bin/env python3
"""Record the built node image in image-release.json."""

import argparse
import json
import os
from pathlib import Path

from verify_release_reproducibility import (
    SUPPORTED_PLATFORMS,
    archived_image_index,
    published_image_index,
)


def platform_digests(index: dict) -> dict[str, str]:
    """The digest of each supported platform. Attestations carry an unknown platform."""
    digests = {}
    for manifest in index["manifests"]:
        platform = manifest["platform"]
        name = f"{platform['os']}/{platform['architecture']}"
        if name in SUPPORTED_PLATFORMS:
            digests[name] = manifest["digest"]
    return digests


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--image-archive", type=Path, help="Read the image from this file instead of its registry."
    )
    args = parser.parse_args()
    if args.image_archive:
        index = archived_image_index(args.image_archive, args.digest)
    else:
        index = published_image_index(f"{args.repository}@{args.digest}")
    image = {
        "repository": args.repository,
        "version_ref": f"{args.repository}:{args.version}",
        "digest": args.digest,
        "labels": [label for label in os.environ["IMAGE_LABELS"].splitlines() if label],
        "platform_digests": platform_digests(index),
    }
    record = {"schema_version": 1, "version": args.version, "images": {"integrated": image}}
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
