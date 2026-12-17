"""Synthetic cold-backup rehearsal. Never connects to a running gateway or user state."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile


def run(*args, cwd=None, expected=0):
    result = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, check=False,
        env={**os.environ, "COPYFILE_DISABLE": "1"},
    )
    if result.returncode != expected:
        raise RuntimeError(f"rehearsal command failed: {args[0]} ({result.returncode})")
    return result.stdout.strip()


def hashes(root):
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def main():
    source = Path(__file__).resolve().parents[3]
    candidate = run("git", "rev-parse", "HEAD", cwd=source)
    previous = "f00d0df125db6873dd3fc11807d06f2e1e1cb2c2"
    checker = str(source / "scripts/telegram_audio_rollback_check.py")
    with tempfile.TemporaryDirectory(prefix="telegram-stt-rollback-") as directory:
        root = Path(directory)
        checkout = root / "checkout"
        profile = root / "synthetic-profile"
        backup = root / "backup"
        profile.mkdir()
        backup.mkdir()
        run("git", "clone", "--shared", "--no-checkout", str(source), str(checkout))
        run("git", "checkout", "--detach", previous, cwd=checkout)
        database = profile / "state.db"
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE session_admissions (status TEXT, outcome TEXT, payload_json TEXT)")
            connection.execute("INSERT INTO session_admissions VALUES ('terminal', 'completed', '{}')")
        # Both canonical and legacy retained-media roots, with no real audio.
        for name in ("cache/documents/native-inputs/baseline.bin", "document_cache/baseline.bin"):
            path = profile / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"synthetic-baseline-media\n")
        original = hashes(profile)
        run(sys.executable, checker, str(database))
        (backup / "previous-commit").write_text(previous + "\n", encoding="utf-8")
        archive = backup / "profile-0.tar"
        run("tar", "-cpf", str(archive), "-C", str(profile), "state.db", "cache/documents", "document_cache")
        archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
        run("git", "checkout", "--detach", candidate, cwd=checkout)
        assert run("git", "rev-parse", "HEAD", cwd=checkout) == candidate
        mixed = json.dumps({"media_message_types": ["audio", "voice"], "fixture": "synthetic"})
        with sqlite3.connect(database) as connection:
            connection.execute("INSERT INTO session_admissions VALUES ('queued', NULL, ?)", (mixed,))
        added = profile / "cache/documents/native-inputs/candidate-only.bin"
        added.write_bytes(b"synthetic-candidate-media\n")
        pending_hash = hashlib.sha256(database.read_bytes()).hexdigest()
        blocked = json.loads(run(sys.executable, checker, str(database), expected=1))
        assert blocked["unsettled"]["queued"] == 1
        assert hashlib.sha256(database.read_bytes()).hexdigest() == pending_hash
        # Only a fixture transition: real scheduling/drain is covered separately
        # by tests/gateway/test_telegram_audio_rollback.py, not claimed here.
        with sqlite3.connect(database) as connection:
            connection.execute("UPDATE session_admissions SET status='terminal', outcome='completed' WHERE status='queued'")
        run(sys.executable, checker, str(database))
        forensic = root / "candidate-snapshot"
        shutil.copytree(profile, forensic)
        with sqlite3.connect(forensic / "state.db") as connection:
            assert mixed in connection.execute(
                "SELECT payload_json FROM session_admissions WHERE payload_json != '{}'"
            ).fetchone()
        # Same cold restore operations as the runbook: remove sidecars and media,
        # extract trusted archive, compare bytes, then switch code back.
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == archive_hash
        for name in ("state.db", "state.db-wal", "state.db-shm"):
            (profile / name).unlink(missing_ok=True)
        for name in ("cache/documents", "document_cache"):
            shutil.rmtree(profile / name)
        run("tar", "-xpf", str(archive), "-C", str(profile))
        with tarfile.open(archive) as snapshot:
            for member in snapshot.getmembers():
                if member.isfile():
                    archived = snapshot.extractfile(member).read()
                    assert hashlib.sha256(archived).digest() == hashlib.sha256(
                        (profile / member.name).read_bytes()
                    ).digest()
        run(sys.executable, checker, str(database))
        run("git", "checkout", "--detach", previous, cwd=checkout)
        assert run("git", "rev-parse", "HEAD", cwd=checkout) == previous
        assert hashes(profile) == original
        assert not added.exists()
        assert hashes(forensic) != original
        print(json.dumps({
            "result": "PASS", "profiles": 1, "restored_files": len(original),
            "restored_hashes_match": True, "archive_sha256": archive_hash,
            "pending_mixed_blocked": True, "checker_read_only": True,
            "candidate_snapshot_separate": True, "previous_commit_restored": previous,
            "live_gateway_accessed": False,
        }, sort_keys=True))


if __name__ == "__main__":
    main()
