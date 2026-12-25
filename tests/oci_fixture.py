"""An OCI image file as buildx writes it for two platforms and two tags."""

import hashlib
import io
import json
import tarfile
from pathlib import Path


def image_config(architecture: str) -> dict:
    return {
        "architecture": architecture,
        "config": {"Env": ["PYTHONUNBUFFERED=1"]},
        "created": "2024-01-01T00:00:00Z",
        "os": "linux",
        "rootfs": {"type": "layers", "diff_ids": [f"sha256:{architecture}"]},
    }


def write_image(path: Path) -> tuple[str, dict[str, str]]:
    """Write the file. Returns the digest of the image and of each platform."""
    files = {}

    def blob(payload: dict) -> str:
        data = json.dumps(payload).encode()
        name = hashlib.sha256(data).hexdigest()
        files[f"blobs/sha256/{name}"] = data
        return f"sha256:{name}"

    digests = {
        architecture: blob({"config": {"digest": blob(image_config(architecture))}})
        for architecture in ("amd64", "arm64")
    }
    entries = [
        {"digest": digest, "platform": {"os": "linux", "architecture": architecture}}
        for architecture, digest in digests.items()
    ]
    # Provenance and SBOM manifests carry no platform of their own.
    attestation = blob({"config": {"digest": blob({})}})
    unknown = {"os": "unknown", "architecture": "unknown"}
    image = blob({"manifests": [*entries, {"digest": attestation, "platform": unknown}]})
    files["index.json"] = json.dumps({"manifests": [{"digest": image}] * 2}).encode()
    with tarfile.open(path, mode="w") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return image, {f"linux/{name}": digest for name, digest in digests.items()}
