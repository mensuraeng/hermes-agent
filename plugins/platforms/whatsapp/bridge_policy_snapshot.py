"""Owner-private, byte-exact nonsecret policy snapshot. No session or secret reads."""

import hashlib
import os
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .bridge_maintenance_errors import MaintenanceDenied


def _read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()  # windows-footgun: ok — owner-only POSIX snapshot; unsupported opens fail closed
                or meta.st_mode & 0o077 or meta.st_size > 16384):
            raise MaintenanceDenied()
        data = os.read(fd, 16385)
        if len(data) > 16384:
            raise MaintenanceDenied()
        return data
    finally:
        os.close(fd)


@dataclass(frozen=True)
class PolicySnapshot:
    original: str = field(repr=False)
    data: bytes = field(repr=False)
    digest: str
    copy: str = field(repr=False)
    directory: object = field(repr=False, compare=False)

    @classmethod
    def capture(cls, original):
        directory = None
        try:
            data = _read(original)
            directory = tempfile.TemporaryDirectory(prefix="hermes-owner-policy-")
            copy = Path(directory.name) / "policy.json"
            with copy.open("xb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            copy.chmod(0o400)
            snapshot = cls(original, data, hashlib.sha256(data).hexdigest(), str(copy), directory)
            snapshot.verify()
            return snapshot
        except Exception:
            if directory:
                directory.cleanup()
            raise MaintenanceDenied() from None

    def verify(self):
        try:
            if (_read(self.original) != self.data or _read(self.copy) != self.data
                    or Path(self.copy).stat().st_mode & 0o222
                    or hashlib.sha256(self.data).hexdigest() != self.digest):
                raise MaintenanceDenied()
        except Exception:
            raise MaintenanceDenied() from None

    def close(self):
        self.directory.cleanup()
