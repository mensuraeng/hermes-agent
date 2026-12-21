"""Source fingerprints shared by startup and maintenance; no import-time I/O."""

import hashlib
from pathlib import Path


def file_content_hash(path: Path) -> str:
    """First 16 hex chars of SHA-256 of *path* ("" if unreadable); bridge.js reports its own as ``/health`` ``scriptHash``."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def bridge_source_hash(bridge_path: Path) -> str:
    """``scriptHash`` over bridge, auth, trusted-owner and archive sources; "" if unreadable.
    The auth helper is in the hash so a long-lived bridge with stale auth code is restarted, not adopted."""
    digest = hashlib.sha256()
    try:
        for path in (bridge_path, bridge_path.with_name("bridge_auth.js"),
                     bridge_path.with_name("trusted_owner.js"),
                     bridge_path.with_name("queue_archive.js")):
            digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    except OSError:
        return ""
    return digest.hexdigest()[:16]
