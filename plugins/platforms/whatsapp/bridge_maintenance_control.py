"""Private filesystem mailbox for the trusted operator; never a model capability.

Files contain only nonsecret lifecycle commands and minimized receipts. No shell,
endpoint, session selector, bearer, text or destination is accepted.
"""

import asyncio
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from .bridge_maintenance import MaintenanceDenied, configured_policy


def canonical_uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise MaintenanceDenied()
    return value


@dataclass(frozen=True)
class Command:
    op: str
    epoch: str
    sequence: int
    hold_id: str
    expires_at: datetime
    expected_hash: str | None = None

    @classmethod
    def parse(cls, value):
        fields = {"op", "epoch", "sequence", "hold_id", "expires_at"}
        if type(value) is not dict or value.get("op") not in {"hold", "respawn", "release"}:
            raise MaintenanceDenied()
        if value["op"] == "respawn":
            fields.add("expected_hash")
        if set(value) != fields or type(value["sequence"]) is not int or not 0 < value["sequence"] < 2**53:
            raise MaintenanceDenied()
        expires = datetime.fromisoformat(value["expires_at"])
        command = cls(value["op"], canonical_uuid(value["epoch"]), value["sequence"],
                      canonical_uuid(value["hold_id"]), expires, value.get("expected_hash"))
        command.check_expiry()
        return command

    def check_expiry(self):
        if self.expires_at.tzinfo is None or not 0 < (self.expires_at - datetime.now(UTC)).total_seconds() <= 30:
            raise MaintenanceDenied()


class Mailbox:
    def __init__(self, directory):
        self.directory = Path(directory)
        meta = self.directory.lstat()
        if (not self.directory.is_absolute() or self.directory.resolve() != self.directory
                or not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077):  # windows-footgun: ok — POSIX owner-only mailbox
            raise MaintenanceDenied()
        self.epoch, self.sequence, self.ok = str(uuid4()), 0, True
        self.task = None

    def _read(self):
        fd = os.open(self.directory / "request.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077 or meta.st_size > 4096:  # windows-footgun: ok — POSIX descriptor and owner validation
                raise MaintenanceDenied()
            return Command.parse(json.loads(os.read(fd, 4097)))
        finally:
            os.close(fd)

    def _write(self, control, *, ok=None, pending=False):
        if ok is not None:
            self.ok = ok
        payload = dict(epoch=self.epoch, sequence=self.sequence, ok=self.ok, pending=pending,
                       held=control.held, phase=control.phase,
                       observed_at=datetime.now(UTC).isoformat())
        if not self.ok:
            payload["error"] = "bridge_maintenance_denied"
        # No destination, process identity, input echo, exception or configuration in receipts.
        with tempfile.NamedTemporaryFile(mode="w", dir=self.directory, prefix="receipt-", delete=False) as out:
            json.dump(payload, out)
            out.flush()
            os.fsync(out.fileno())
            temporary = out.name
        os.replace(temporary, self.directory / "status.json")

    async def step(self, control):
        try:
            command = await asyncio.to_thread(self._read)
        except FileNotFoundError:
            await asyncio.to_thread(self._write, control)
            return
        except (OSError, ValueError, TypeError, AttributeError, MaintenanceDenied):
            await asyncio.to_thread(self._write, control, ok=False)
            return
        if command.epoch != self.epoch or command.sequence != self.sequence + 1:
            # Retained request files are inert; never replay after a crash/restart.
            await asyncio.to_thread(self._write, control)
            return
        self.sequence = command.sequence
        await asyncio.to_thread(self._write, control, ok=True, pending=True)
        try:
            command.check_expiry()
            await control.request(command.op, command.hold_id, expected_hash=command.expected_hash)
        except Exception:
            await asyncio.to_thread(self._write, control, ok=False)
            return
        await asyncio.to_thread(self._write, control, ok=True)

    async def serve(self, control):
        try:
            while True:
                await self.step(control)
                await asyncio.sleep(1)
        except Exception:
            control.fail_closed()
            self.ok = False
            raise MaintenanceDenied() from None

    def start(self, control):
        self._write(control)
        self.task = asyncio.create_task(self.serve(control))


def prepare_control(extra):
    configured_policy(extra)
    directory = extra.get("bridge_maintenance_directory")
    if directory is None:
        return None
    if extra.get("bridge_maintenance_enabled") is not True or type(directory) is not str:
        raise MaintenanceDenied()
    return Mailbox(directory)


async def stop_control(owner):
    mailbox = getattr(owner, "_maintenance_mailbox", None)
    if mailbox and mailbox.task:
        mailbox.task.cancel()
        try:
            await mailbox.task
        except asyncio.CancelledError:
            pass
        except Exception:
            owner._maintenance.fail_closed()
            mailbox.ok = False
