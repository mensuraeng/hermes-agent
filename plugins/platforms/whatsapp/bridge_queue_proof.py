"""Trusted host pre-stop proof; no import-time I/O or maintenance route to a bot."""
import re

import aiohttp

from .bridge_maintenance_errors import MaintenanceDenied


async def require_queue_proof(control):
    # The installed bridge has no preservation proof. No fallback to unsafe stop.
    if "--queue-archive" not in control.launch.argv:
        raise MaintenanceDenied()
    control.launch.verify_policy()
    control._active()
    owner = control.owner
    timeout = aiohttp.ClientTimeout(total=2)
    async with aiohttp.ClientSession() as session:
        ok, health = await control.authenticate(
            session, owner._bridge_url("").rstrip("/"), owner._bridge_token, timeout)
    control._active()
    control.launch.verify_policy()
    proof = health.get("queueArchive", {}) if isinstance(health, dict) else {}
    if (not ok or not isinstance(health, dict) or health.get("scriptHash") != control.source_hash()
            or health.get("ownerPolicyHash") != control.launch.policy.digest
            or type(proof) is not dict
            or set(proof) != {"state", "durable", "records", "chain_sha256", "bytes", "transport_enabled", "replay_enabled"}
            or proof.get("state") != "preserving_only" or proof.get("durable") is not True
            or proof.get("transport_enabled") is not False or proof.get("replay_enabled") is not False
            or type(proof.get("records")) is not int or proof["records"] < 0
            or type(proof.get("bytes")) is not int or not 0 <= proof["bytes"] <= 32 * 1024 * 1024
            or type(proof.get("chain_sha256")) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", proof["chain_sha256"])):
        raise MaintenanceDenied()
    # Host retains only a receipt, never event payloads or a session artifact.
    control.queue_receipt = dict(proof)
