"""Offline rollback gate and candidate-side draining preserve mixed native admissions."""

import asyncio
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from unittest.mock import AsyncMock, patch

import pytest

from gateway.config import GatewayConfig, Platform, PlatformConfig
from gateway.platforms.base import merge_pending_message_event
from gateway.platforms.event import MessageType
from gateway.run import GatewayRunner
from gateway.session_authority import initialize_session_authority
from gateway.session_envelope import restore_native
from gateway.session_results import execution_result
from persistence_assembly import close_stores_under
from plugins.platforms.telegram.adapter import TelegramAdapter
from tests.gateway.test_telegram_audio_file_stt import _event


def _check(*databases):
    return subprocess.run(
        [sys.executable, "scripts/telegram_audio_rollback_check.py", *map(str, databases)],
        capture_output=True, text=True, timeout=15, check=False,
    )


@pytest.mark.parametrize("status", ["queued", "started", "unknown"])
def test_rollback_gate_refuses_every_unsettled_status_without_modifying_data(tmp_path, status):
    database = tmp_path / "state.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE session_admissions(status TEXT, outcome TEXT, payload_json TEXT)")
        conn.execute("INSERT INTO session_admissions VALUES (?, NULL, ?)",
                     (status, json.dumps({"origins": ["audio", "voice"]})))
    before = database.read_bytes()
    checked = _check(database)
    assert checked.returncode == 1, checked.stdout + checked.stderr
    assert json.loads(checked.stdout)["unsettled"][status] == 1
    assert database.read_bytes() == before


def test_rollback_gate_fails_closed_for_missing_schema_and_checks_all_profiles(tmp_path):
    clear, blocked = tmp_path / "clear.db", tmp_path / "blocked.db"
    for path in (clear, blocked):
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE session_admissions(status TEXT, outcome TEXT)")
    with sqlite3.connect(blocked) as conn:
        conn.execute("INSERT INTO session_admissions VALUES ('terminal', 'steering')")
    assert _check(clear).returncode == 0
    assert _check(clear, blocked).returncode == 1
    with sqlite3.connect(blocked) as conn:
        conn.execute("UPDATE session_admissions SET outcome = NULL")
    assert _check(blocked).returncode == 2
    missing = tmp_path / "absent.db"
    assert _check(missing).returncode == 2
    assert not missing.exists()
    empty = tmp_path / "wrong-schema.db"
    with sqlite3.connect(empty):
        pass
    assert _check(empty).returncode == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [MessageType.AUDIO, MessageType.DOCUMENT])
async def test_drain_mixed_admission_before_rollback_preserves_origins_and_bytes(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("TELEGRAM_ALLOWED_USERS", "1")
    runner = GatewayRunner(GatewayConfig(stt_transcribe_audio_files=True, sessions_dir=tmp_path / "sessions"))
    runner.config.stt_echo_transcripts = False
    adapter = TelegramAdapter(PlatformConfig(enabled=True, token="fake"))
    adapter.send = AsyncMock(side_effect=AssertionError("No transport sends in offline rollback test"))
    runner.adapters = {Platform.TELEGRAM: adapter}
    authority = await initialize_session_authority(runner, profile_id="default", instance_id="rollback-test")
    scheduled = authority._schedule
    monkeypatch.setattr(authority, "_schedule", lambda ref: None)
    file, voice = tmp_path / "file.m4a", tmp_path / "voice.ogg"
    file.write_bytes(b"synthetic file")
    voice.write_bytes(b"synthetic voice")
    pending = {}
    merge_pending_message_event(pending, "k", _event(file, kind))
    merge_pending_message_event(pending, "k", _event(voice, MessageType.VOICE, "audio/ogg"))
    event = pending["k"]
    event.message_id = "synthetic-rollback-1"
    delivered = []

    async def turn(restored, *_args, **_kwargs):
        assert restored.media_message_types == [kind.value, "voice"]
        text = await runner._prepare_inbound_message_text(event=restored, source=restored.source, history=[])
        assert "voice preserved" in text and "15 minutes" in text
        delivered.append(text)
        execution_result.get()["result"] = {"final_response": "", "messages": []}

    monkeypatch.setattr(runner, "_handle_message_with_agent", turn)
    home = authority.persistence.scope.profile_dir
    database = home / "state.db"
    try:
        receipt = await authority.admit_native(event)
        row = authority.persistence.admissions.get(admission_id=receipt.admission_id)
        payload = row.payload
        restored = restore_native(payload)
        retained = [(Path(path), Path(path).read_bytes()) for path in restored.media_urls]
        assert restored.media_message_types == [kind.value, "voice"]
        assert _check(database).returncode == 1  # The direct revert from the old report is blocked.
        # Quiesced pre-drain backup: completion normally releases native input media.
        backup = tmp_path / "candidate-only-backup"
        backup.mkdir()
        with sqlite3.connect(database) as source, sqlite3.connect(backup / "state.db") as target:
            source.backup(target)
        for path, _ in retained:
            saved = backup / path.relative_to(home)
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, saved)
        # Adapter cache files can disappear; the admission retains its committed bytes.
        file.unlink()
        voice.unlink()
        monkeypatch.setattr(authority, "_schedule", scheduled)
        with patch("speech.transcription.audio._probe_audio_duration", return_value=901), patch(
            "speech.transcription.transcriber.transcribe_audio",
            return_value={"success": True, "transcript": "voice preserved", "provider": "mock"},
        ) as stt:
            scheduled(receipt.ref)
            await asyncio.wait_for(authority.sessions[receipt.ref.session_id].task, timeout=15)
        assert stt.call_count == 1 and len(delivered) == 1
        after = authority.persistence.admissions.get(admission_id=receipt.admission_id)
        assert (after.status, after.outcome) == ("terminal", "completed")
        assert after.payload == payload
        assert after.payload["native_text_v1"]["event"]["media_message_types"] == [kind.value, "voice"]
        assert not authority.persistence.admissions.list(session_id=receipt.ref.session_id)
        assert _check(database).returncode == 0  # Old recovery has no pending mixed input to restore.
        assert _check(backup / "state.db").returncode == 1  # Restore this backup ONLY with the candidate.
        # Exercise forensic recovery of backed-up bytes without replaying the completed admission.
        for path, data in retained:
            saved = backup / path.relative_to(home)
            assert saved.read_bytes() == data
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(saved, path)
        assert restore_native(after.payload).media_message_types == [kind.value, "voice"]
    finally:
        close_stores_under(home)
