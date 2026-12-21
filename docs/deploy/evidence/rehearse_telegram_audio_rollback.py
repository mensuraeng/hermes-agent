"""Code-only return and separate cold recovery using control state; no running gateway."""

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time

BASELINE = "f00d0df125db6873dd3fc11807d06f2e1e1cb2c2"
PARTS = ("state.db", "state.db-wal", "state.db-shm", "cache/documents", "document_cache")


def run(*args, cwd=None, expected=0):
    result = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, check=False, timeout=120,
        env={**os.environ, "COPYFILE_DISABLE": "1", "GIT_NO_LAZY_FETCH": "1"},
    )
    if result.returncode != expected:
        raise RuntimeError(f"rehearsal command failed: {args[0]} ({result.returncode})")
    return result.stdout.strip()


def hashes(root):
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*")) if path.is_file()
        and not any(part.startswith(".telegram-stt-quarantine-") for part in path.relative_to(root).parts)
    }


def prepare_checkout(source, checkout, candidate):
    # Avoid copying every ref and checking out unrelated blobs from a large partial clone.
    # All writes are confined to this new repository; the source object store is read-only.
    run("git", "init", "-q", str(checkout))
    objects = run("git", "rev-parse", "--path-format=absolute", "--git-path", "objects", cwd=source)
    (checkout / ".git/objects/info/alternates").write_text(objects + "\n", encoding="utf-8")
    paths = run("git", "diff", "--name-only", BASELINE, candidate, cwd=source).splitlines()
    runtime = [f"/{path}" for path in paths if path.startswith(("gateway/", "hermes_cli/", "scripts/", "speech/"))]
    if not runtime:
        raise RuntimeError("No runtime paths selected")
    (checkout / ".git/info/sparse-checkout").write_text("\n".join(runtime) + "\n", encoding="utf-8")
    run("git", "config", "core.sparseCheckout", "true", cwd=checkout)
    run("git", "config", "core.sparseCheckoutCone", "false", cwd=checkout)
    run("git", "checkout", "--detach", BASELINE, cwd=checkout)
    return runtime


def switch(checkout, commit):
    run("git", "checkout", "--detach", commit, cwd=checkout)
    assert run("git", "rev-parse", "HEAD", cwd=checkout) == commit
    assert not run("git", "status", "--porcelain", cwd=checkout)


def snapshot(profile, destination, commit):
    destination.mkdir(mode=0o700)
    (destination / "baseline-commit").write_text(commit + "\n", encoding="utf-8")
    parts = [name for name in PARTS if (profile / name).exists()]
    archive = destination / "profile-0.tar"
    run("tar", "-cpf", str(archive), "-C", str(profile), *parts)
    manifest = run("shasum", "-a", "256", "baseline-commit", "profile-0.tar", cwd=destination)
    (destination / "SHA256SUMS").write_text(manifest + "\n", encoding="utf-8")
    run("shasum", "-a", "256", "-c", "SHA256SUMS", cwd=destination)
    return archive


def recover(profile, archive, quarantine):
    quarantine.mkdir(mode=0o700)
    for name in PARTS:
        path = profile / name
        if path.exists():
            target = quarantine / name
            target.parent.mkdir(parents=True, exist_ok=True)
            path.rename(target)
    run("tar", "-xpf", str(archive), "-C", str(profile))
    with tarfile.open(archive) as saved:
        for member in saved.getmembers():
            if member.isfile():
                assert hashlib.sha256(saved.extractfile(member).read()).digest() == hashlib.sha256(
                    (profile / member.name).read_bytes()).digest()


def exercise(root, source, candidate):
    checkout, profile = root / "checkout", root / "control-profile"
    checker = str(source / "scripts/telegram_audio_rollback_check.py")
    started = time.perf_counter()
    runtime = prepare_checkout(source, checkout, candidate)
    setup_seconds = round(time.perf_counter() - started, 3)
    profile.mkdir()
    database = profile / "state.db"
    with sqlite3.connect(database) as connection:  # health: allow HX015 -- isolated control database; no live owner
        connection.execute("CREATE TABLE session_admissions (status TEXT, outcome TEXT, payload_json TEXT)")
        connection.execute("INSERT INTO session_admissions VALUES ('terminal', 'completed', '{}')")
    for name in ("cache/documents/native-inputs/baseline.bin", "document_cache/baseline.bin"):
        path = profile / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"control-baseline-media\n")
    original = hashes(profile)
    run(sys.executable, checker, str(database))
    archive = snapshot(profile, root / "baseline-backup", BASELINE)
    archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
    switch(checkout, candidate)
    mixed = json.dumps({"media_message_types": ["audio", "voice"], "fixture": "control"})
    with sqlite3.connect(database) as connection:  # health: allow HX015 -- isolated control database; no live owner
        connection.execute("INSERT INTO session_admissions VALUES ('queued', NULL, ?)", (mixed,))
    added = profile / "cache/documents/native-inputs/candidate-only.bin"
    added.write_bytes(b"control-candidate-media\n")
    pending_hash = hashlib.sha256(database.read_bytes()).hexdigest()
    blocked = json.loads(run(sys.executable, checker, str(database), expected=1))
    assert blocked["unsettled"]["queued"] == 1
    assert hashlib.sha256(database.read_bytes()).hexdigest() == pending_hash
    # Control transition only; real FIFO execution is covered by the durable-admission contracts.
    with sqlite3.connect(database) as connection:  # health: allow HX015 -- isolated control database; no live owner
        connection.execute("UPDATE session_admissions SET status='terminal', outcome='completed' WHERE status='queued'")
    run(sys.executable, checker, str(database))
    snapshot(profile, root / "candidate-snapshot", candidate)
    candidate_state = hashes(profile)
    switch(checkout, BASELINE)
    assert hashes(profile) == candidate_state
    assert added.exists()
    # Separate, explicitly authorized manual recovery: retain all candidate bytes in quarantine.
    switch(checkout, candidate)
    run(sys.executable, checker, str(database))
    snapshot(profile, root / "candidate-recovery", candidate)
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == archive_hash
    quarantine = profile / (".telegram-stt-quarantine-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    recover(profile, archive, quarantine)
    assert hashes(quarantine) == candidate_state
    assert hashes(profile) == original
    assert (quarantine / "cache/documents/native-inputs/candidate-only.bin").exists()
    run(sys.executable, checker, str(database))
    switch(checkout, BASELINE)
    return {
        "result": "PASS", "profiles": 1, "restored_files": len(original),
        "restored_hashes_match": True, "archive_sha256": archive_hash,
        "pending_mixed_blocked": True, "checker_read_only": True,
        "candidate_snapshot_separate": True, "baseline_commit_restored": BASELINE,
        "code_only_state_unchanged": True, "manual_recovery_quarantined": True,
        "quarantine_hashes_match": True, "candidate_media_retained": True,
        "live_gateway_accessed": False, "candidate_commit": candidate,
        "git_setup_seconds": setup_seconds, "runtime_paths": len(runtime),
    }


def main():
    started = time.perf_counter()
    source = Path(__file__).resolve().parents[3]
    candidate = run("git", "rev-parse", "HEAD", cwd=source)
    with tempfile.TemporaryDirectory(prefix="telegram-stt-rollback-") as directory:
        result = exercise(Path(directory), source, candidate)
    result["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
