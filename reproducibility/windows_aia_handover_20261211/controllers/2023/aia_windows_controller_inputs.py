"""Read only the bytes permitted by the reviewed AIA object mapping."""

import base64
import hashlib
import io
from pathlib import PurePosixPath


def verified_image(root, record):
    """Return the verified bytes as the stream consumed by the decoder."""
    relative = record["school_relative_path"]
    prefix = "gs://research-bucket.example.invalid/"
    uri = record["uri"]
    object_name = uri.removeprefix(prefix)
    path = PurePosixPath(relative)
    if (not uri.startswith(prefix) or relative != "data/bucket/" + object_name or path.is_absolute()
            or ".." in path.parts or "\\" in relative or ":" in relative
            or path.as_posix() != relative or path.suffix != ".npz"):
        raise ValueError(f"Invalid AIA object mapping: {relative}")
    target = root.joinpath(*path.parts).resolve(strict=True)
    if not target.is_relative_to(root):
        raise ValueError(f"AIA input resolves outside the school root: {relative}")
    expected = int(record["historical_bytes"])
    if not 0 < expected < 32 * 1024**2:
        raise ValueError(f"Invalid AIA object size: {relative}")
    with target.open("rb") as file:
        data = file.read(expected + 1)
    historical = hashlib.md5(data, usedforsecurity=False).digest()
    if (len(data) != expected
            or hashlib.sha256(data).hexdigest() != record["school_manifest_sha256"]
            or historical != base64.b64decode(record["historical_md5_base64"], validate=True)):
        raise ValueError(f"School input fails its historical MD5 or school SHA-256 pin: {relative}")
    return io.BytesIO(data)
