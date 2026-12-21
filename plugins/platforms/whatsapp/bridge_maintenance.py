"""Trusted, in-process owner maintenance. No CLI, model tool or HTTP control route."""

import asyncio
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from uuid import UUID, uuid4

import aiohttp

from .bridge_maintenance_errors import MaintenanceDenied
from .bridge_policy_snapshot import PolicySnapshot
from .bridge_queue_proof import require_queue_proof


def bridge_argv(node, script, port, session, mode, extra):
    """Only the owner's nonsecret config selects the policy; never a model request."""
    argv = [node, str(script), "--port", str(port), "--session", str(session), "--mode", mode]
    policy = configured_policy(extra)
    if policy is not None:
        argv.extend(["--owner-policy", policy])
    archive = extra.get("queue_archive_directory")
    if archive is not None:
        if (extra.get("bridge_maintenance_enabled") is not True or not policy
                or type(archive) is not str or not Path(archive).is_absolute()
                or "\n" in archive or not archive):
            raise MaintenanceDenied()
        argv.extend(["--queue-archive", archive])
    return argv


def configured_policy(extra):
    policy = extra.get("owner_policy")
    if policy is not None:
        if not isinstance(policy, str) or not Path(policy).is_absolute() or "\n" in policy:
            raise MaintenanceDenied()
    if extra.get("bridge_maintenance_enabled") is True and not policy:
        raise MaintenanceDenied()
    return policy


@dataclass(frozen=True)
class Launch:
    argv: tuple
    env: MappingProxyType
    umask: int
    policy: object = None

    @classmethod
    def snapshot(cls, argv, env, umask):
        args = list(argv)
        policy = None
        if "--owner-policy" in args:
            index = args.index("--owner-policy") + 1
            policy = PolicySnapshot.capture(args[index])
            args[index] = policy.copy
            args.extend(["--owner-policy-sha256", policy.digest])
        return cls(tuple(args), MappingProxyType(dict(env)), umask, policy)

    def verify_policy(self):
        if self.policy is None:
            raise MaintenanceDenied()
        self.policy.verify()


def is_held(owner):
    control = getattr(owner, "_maintenance", None)
    return bool(control and control.held)


class OwnerMaintenance:
    """Serial owner state machine. Errors retain hold; no automatic retry/release.

    A hold retains the platform lock and never publishes a fatal adapter. The gateway's
    reconnect watcher only retries entries in _failed_platforms; pre-existing or raced
    entries are refused. This is not a pause for other platforms or external senders.
    """

    def __init__(self, owner, launch, spawn, record, source_hash, listeners, authenticate,
                 queue_proof=require_queue_proof):
        self.owner, self.launch = owner, launch
        self.spawn, self.record = spawn, record
        self.source_hash, self.listeners, self.authenticate = source_hash, listeners, authenticate
        self.queue_proof = queue_proof
        self.process = owner._bridge_process
        self.lock = asyncio.Lock()
        self.hold_id = None
        self.phase = "running"
        self.expected_hash = self.ready_instance = None

    @property
    def held(self):
        return self.hold_id is not None

    def _active(self):
        a = self.owner
        runner = getattr(a, "gateway_runner", None)
        if (getattr(a, "_maintenance", None) is not self or not a._running
                or getattr(a, "_shutting_down", False) or a.has_fatal_error
                or runner is None or runner.adapters.get(a.platform) is not a
                or a.platform in runner._failed_platforms
                or getattr(runner, "_stop_requested_by_signal", False)
                or a._bridge_process is not self.process or a._bridge_port != 3000
                or getattr(a, "_runtime_status_platform_key", "")):
            raise MaintenanceDenied()

    def fail_closed(self):
        self.hold_id = self.hold_id or str(uuid4())
        self.phase = "control_failed"

    async def request(self, action, hold_id, *, expected_hash=None):
        """Call only on the owner's event loop, from an authorized trusted host task."""
        try:
            if type(hold_id) is not str or str(UUID(hold_id)) != hold_id:
                raise MaintenanceDenied()
        except (ValueError, AttributeError):
            raise MaintenanceDenied() from None
        handlers = {"hold": self._hold, "respawn": self._respawn, "release": self._release}
        if type(action) is not str or action not in handlers or (action != "respawn" and expected_hash is not None):
            raise MaintenanceDenied()
        if self.lock.locked():
            raise MaintenanceDenied()  # Never queue a delayed lifecycle effect.
        async with self.lock:
            self._active()
            if action == "hold":
                if self.held or self.process is None or self.process.poll() is not None:
                    raise MaintenanceDenied()
                self.hold_id, self.phase = hold_id, "holding"
            elif self.hold_id != hold_id:
                raise MaintenanceDenied()
            try:
                await handlers[action](expected_hash)
            except Exception:
                raise MaintenanceDenied() from None
            return {"held": self.held, "phase": self.phase}

    async def _hold(self, expected_hash=None):
        a = self.owner
        # The fence is already set before the first await or child signal.
        if a._poll_task:
            a._poll_task.cancel()
            _, pending = await asyncio.wait({a._poll_task}, timeout=5)
            if pending:
                raise MaintenanceDenied()
            try:
                a._poll_task.result()
            except asyncio.CancelledError:
                pass
        a._poll_task = None
        if a._http_session:
            await a._http_session.close()
        a._http_session = None
        await self.queue_proof(self)
        self._active()
        a._terminate_bridge(force=False)
        try:
            await asyncio.to_thread(self.process.wait, 5)
        except subprocess.TimeoutExpired:
            raise MaintenanceDenied() from None
        self._active()
        if self.process.poll() is None:
            raise MaintenanceDenied()
        self.phase = "stopped"

    async def _respawn(self, expected_hash):
        if (self.phase != "stopped" or type(expected_hash) is not str
                or not re.fullmatch(r"[0-9a-f]{16}", expected_hash)
                or self.process.poll() is None):
            raise MaintenanceDenied()
        # Inspect only; never kill a listener selected by port or stale pid file.
        if await asyncio.to_thread(self.listeners, self.owner._bridge_port):
            raise MaintenanceDenied()
        self._active()
        if self.source_hash() != expected_hash:
            raise MaintenanceDenied()
        self.launch.verify_policy()
        self.expected_hash = expected_hash
        self.process = self.spawn(list(self.launch.argv), self.owner._bridge_log_fh,
                                  dict(self.launch.env), self.launch.umask)
        self.owner._bridge_process = self.process
        self.phase = "starting"
        self.record(self.process)
        # One spawn only; bounded observation, never a permissive startup success.
        await asyncio.wait_for(self._wait_ready(), timeout=30)

    async def _wait_ready(self):
        while True:
            self._active()
            if self.process.poll() is not None:
                raise MaintenanceDenied()
            try:
                self.ready_instance = await self._proof()
                self._active()
                self.phase = "ready_held"
                return
            except (aiohttp.ClientError, TimeoutError, MaintenanceDenied):
                await asyncio.sleep(1)

    async def _proof(self):
        self.launch.verify_policy()
        a = self.owner
        timeout = aiohttp.ClientTimeout(total=2)
        async with aiohttp.ClientSession() as session:
            ok, health = await self.authenticate(session, a._bridge_url("").rstrip("/"), a._bridge_token, timeout)
            if (not ok or not isinstance(health, dict) or health.get("status") != "connected"
                    or health.get("session") != str(a._session_path)
                    or health.get("scriptHash") != self.expected_hash
                    or health.get("ownerPolicyHash") != self.launch.policy.digest):
                raise MaintenanceDenied()
            async with session.post(a._bridge_url("owner-capability"), json={"op": "status"},
                                    headers={"Authorization": "Bearer " + a._bridge_token}, timeout=timeout, allow_redirects=False) as response:
                if response.status != 200:
                    raise MaintenanceDenied()
                payload = await response.json()
        proof = payload.get("status", {}) if isinstance(payload, dict) and payload.get("ok") is True else {}
        try:
            stamp = datetime.fromisoformat(proof["observed_at"].replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - stamp).total_seconds()
            instance = str(UUID(proof["owner_instance"]))
            valid = (proof.get("company") == "mensura" and 0 <= age <= 5
                     and all(proof.get(key) is True for key in ("connected", "number_bound", "authenticated_owner")))
        except (KeyError, ValueError, TypeError, AttributeError):
            raise MaintenanceDenied() from None
        self.launch.verify_policy()
        if not valid or self.source_hash() != self.expected_hash:
            raise MaintenanceDenied()
        return instance

    async def _release(self, expected_hash=None):
        if "--queue-archive" in self.launch.argv:
            raise MaintenanceDenied()  # This candidate never enables polling or replies.
        if self.phase != "ready_held" or self.process.poll() is not None:
            raise MaintenanceDenied()
        instance = await self._proof()
        self._active()
        if instance != self.ready_instance or self.process.poll() is not None:
            raise MaintenanceDenied()
        # No await between the final proof/fence and attaching normal polling.
        self.owner._attach_to_bridge(self.process)
        self.hold_id, self.phase = None, "running"
