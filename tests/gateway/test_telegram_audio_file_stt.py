"""Telegram file audio shares voice STT, with a pre-transcription duration budget."""

import asyncio
import logging
import os
import subprocess
import threading
import time
import wave
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from gateway.config import GatewayConfig, Platform, PlatformConfig, load_gateway_config
from gateway.platforms.base import merge_pending_message_event
from gateway.platforms.event import MessageEvent, MessageType
from gateway.run import GatewayRunner
from gateway.session import SessionSource
from gateway.session_envelope import restore_native, snapshot_native
from speech.transcription.audio import _find_ffmpeg_binary, _find_ffprobe_binary
from speech.transcription.command import _transcribe_command_stt
from speech.transcription.local import _transcribe_local_command
from plugins.platforms.telegram.adapter import TelegramAdapter
import hermes_yaml as yaml


def _runner(**stt):
    runner = GatewayRunner.__new__(GatewayRunner)
    runner.config = GatewayConfig.from_dict({"stt": {"transcribe_audio_files": True, **stt}})
    runner.adapters = {}
    runner._model = "test-model"
    runner._base_url = ""
    runner._has_setup_skill = lambda: False
    return runner


def _event(path, kind=MessageType.AUDIO, mime="audio/mp4", platform=Platform.TELEGRAM):
    return MessageEvent(
        text="Please summarize", message_type=kind,
        source=SessionSource(platform=platform, chat_id="1", chat_type="dm", user_id="1"),
        media_urls=[str(path)], media_types=[mime],
    )


def _wav(tmp_path, seconds):
    path = tmp_path / "synthetic.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(1)
        audio.setframerate(10)
        audio.writeframes(b"\x80" * int(seconds * 10))
    return path


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [MessageType.AUDIO, MessageType.DOCUMENT])
async def test_m4a_file_reaches_agent_input_as_transcript(tmp_path, kind, caplog):
    caplog.set_level(logging.DEBUG)
    event = _event(tmp_path / "synthetic.m4a", kind)
    runner = _runner()
    with patch("speech.transcription.audio._probe_audio_duration", return_value=45), patch(
        "speech.transcription.transcriber.transcribe_audio",
        return_value={"success": True, "transcript": "synthetic spoken words", "provider": "local"},
    ) as stt:
        text = await runner._prepare_inbound_message_text(event=event, source=event.source, history=[])
    stt.assert_called_once_with(event.media_urls[0], None, "gateway")
    assert '"synthetic spoken words"' in text
    assert "synthetic spoken words" not in caplog.text
    assert "Please summarize" in text
    assert "synthetic.m4a" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [MessageType.AUDIO, MessageType.DOCUMENT])
@pytest.mark.parametrize("failure", ["unsuccessful", "exception"])
async def test_file_stt_failure_keeps_attachment_and_next_turn(tmp_path, kind, failure, caplog):
    caplog.set_level(logging.DEBUG)
    runner = _runner()
    first = _event(tmp_path / "failed.m4a", kind)
    following = _event(tmp_path / "following.m4a", kind)
    rejected = {"success": False, "error": "stderr: PARTIAL_256"}
    outcome = rejected if failure == "unsuccessful" else RuntimeError("stderr: PARTIAL_256")
    transcript = "control transcript privacy canary"
    with patch("speech.transcription.audio._probe_audio_duration", return_value=45), patch(
        "speech.transcription.transcriber.transcribe_audio",
        side_effect=[outcome, {"success": True, "transcript": transcript, "provider": "local"}],
    ) as stt, patch(
        "speech.transcription.transcriber.transcribe_audio_local_fallback", return_value=rejected,
    ) as fallback:
        text = await runner._prepare_inbound_message_text(event=first, source=first.source, history=[])
        assert "could not be transcribed automatically" in text
        assert "failed.m4a" in text and "Please summarize" in text
        text = await runner._prepare_inbound_message_text(event=following, source=following.source, history=[])
    assert transcript in text and "following.m4a" in text
    assert stt.call_count == 2
    assert fallback.call_count == int(failure == "unsuccessful")
    assert transcript not in caplog.text
    assert "PARTIAL_256" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds,accepted", [(900, True), (900.1, False), (901, False)])
async def test_duration_limit_before_stt(tmp_path, seconds, accepted):
    event = _event(_wav(tmp_path, seconds), mime="audio/wav")
    with patch("speech.transcription.audio._probe_audio_duration", return_value=seconds), patch(
        "speech.transcription.transcriber.transcribe_audio",
        return_value={"success": True, "transcript": "within budget", "provider": "local"},
    ) as stt:
        text = await _runner()._prepare_inbound_message_text(event=event, source=event.source, history=[])
    assert stt.call_count == int(accepted)
    if not accepted:
        assert "15 minutes" in text
        assert "not transcribed" in text
        assert "synthetic.wav" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("duration", [None, 0, -1, float("nan"), float("inf")])
async def test_unknown_duration_fails_closed(tmp_path, duration):
    event = _event(tmp_path / "synthetic.m4a")
    with patch("speech.transcription.audio._probe_audio_duration", return_value=duration), patch(
        "speech.transcription.transcriber.transcribe_audio",
    ) as stt:
        text = await _runner()._prepare_inbound_message_text(event=event, source=event.source, history=[])
    stt.assert_not_called()
    assert "duration could not be verified" in text
    assert "not transcribed" in text
    assert "synthetic.m4a" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [{"transcribe_audio_files": False}, {"enabled": False}])
async def test_file_stt_can_be_disabled(tmp_path, settings):
    event = _event(tmp_path / "synthetic.m4a")
    with patch("speech.transcription.transcriber.transcribe_audio") as stt:
        text = await _runner(**settings)._prepare_inbound_message_text(event=event, source=event.source, history=[])
    stt.assert_not_called()
    assert "synthetic.m4a" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("platform,mime", [(Platform.DISCORD, "audio/mp4"), (Platform.TELEGRAM, "application/pdf")])
async def test_non_telegram_and_non_audio_documents_keep_existing_routing(tmp_path, platform, mime):
    event = _event(tmp_path / "synthetic.bin", MessageType.DOCUMENT, mime, platform)
    with patch("speech.transcription.audio._probe_audio_duration") as probe, patch(
        "speech.transcription.transcriber.transcribe_audio",
    ) as stt:
        await _runner()._prepare_inbound_message_text(event=event, source=event.source, history=[])
    probe.assert_not_called()
    stt.assert_not_called()


@pytest.mark.asyncio
async def test_pending_file_transcribes_once(tmp_path):
    event = _event(tmp_path / "synthetic.m4a")
    runner = _runner()
    with patch("speech.transcription.audio._probe_audio_duration", return_value=45), patch(
        "speech.transcription.transcriber.transcribe_audio",
        return_value={"success": True, "transcript": "queued file words", "provider": "local"},
    ) as stt:
        first, transcripts = await runner._transcribe_pending_audio_event_once(event)
        second = await runner._prepare_inbound_message_text(event=event, source=event.source, history=[])
    stt.assert_called_once()
    assert transcripts == ["queued file words"]
    assert "queued file words" in first and "queued file words" in second


@pytest.mark.asyncio
@pytest.mark.parametrize("file_first", [False, True])
@pytest.mark.parametrize("voice_mime", ["audio/ogg", ""])
@pytest.mark.parametrize("file_kind", [MessageType.AUDIO, MessageType.DOCUMENT])
async def test_merged_voice_and_long_file_keep_separate_budgets(tmp_path, file_first, voice_mime, file_kind):
    voice = _event(tmp_path / "voice.ogg", MessageType.VOICE, voice_mime)
    file = _event(tmp_path / "long.m4a", file_kind)
    pending = {}
    for event in ([file, voice] if file_first else [voice, file]):
        merge_pending_message_event(pending, "k", event)
    event = pending["k"]
    with patch("speech.transcription.audio._probe_audio_duration", return_value=901), patch(
        "speech.transcription.transcriber.transcribe_audio",
        return_value={"success": True, "transcript": "voice still works", "provider": "local"},
    ) as stt:
        text, transcripts = await _runner()._transcribe_pending_audio_event_once(event)
    stt.assert_called_once_with(str(tmp_path / "voice.ogg"), None, "gateway")
    assert transcripts == ["voice still works"]
    assert "15 minutes" in text
    runner = _runner()
    image_paths, audio_paths, audio_file_paths, videos = runner._classify_inbound_media(event, False, runner=runner)
    assert audio_paths == event.media_urls
    assert not image_paths and not audio_file_paths and not videos


@pytest.mark.asyncio
async def test_native_roundtrip_retains_mixed_attachment_limits(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_ALLOWED_USERS", "1")
    runner = GatewayRunner(GatewayConfig(stt_transcribe_audio_files=True, sessions_dir=tmp_path / "sessions"))
    runner.adapters = {Platform.TELEGRAM: TelegramAdapter(PlatformConfig(enabled=True, token="fake"))}
    voice = _event(_wav(tmp_path, 1), MessageType.VOICE, "audio/wav")
    file = _event(tmp_path / "long.m4a")
    (tmp_path / "long.m4a").write_bytes(b"synthetic invalid container")
    pending = {"k": voice}
    merge_pending_message_event(pending, "k", file)
    restored = restore_native(snapshot_native(runner, pending["k"]))
    assert restored.media_message_types == ["voice", "audio"]
    with patch("speech.transcription.audio._probe_audio_duration", return_value=901), patch(
        "speech.transcription.transcriber.transcribe_audio",
        return_value={"success": True, "transcript": "voice survives recovery", "provider": "mock"},
    ) as stt:
        text, transcripts = await runner._transcribe_pending_audio_event_once(restored)
    assert stt.call_count == 1
    assert transcripts == ["voice survives recovery"]
    assert "15 minutes" in text


@pytest.mark.parametrize("value,expected", [(False, False), ("false", False), (True, True)])
def test_file_stt_config_from_yaml(tmp_path, monkeypatch, value, expected):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"stt": {"transcribe_audio_files": value}}))
    assert load_gateway_config().stt_transcribe_audio_files is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds,accepted", [(900, True), (900.1, False)])
async def test_real_cached_wav_duration_enforces_budget(tmp_path, seconds, accepted):
    if not _find_ffprobe_binary():
        pytest.skip("ffprobe is required for the real metadata probe")
    event = _event(_wav(tmp_path, seconds), mime="audio/wav")
    with patch("speech.transcription.transcriber.transcribe_audio",
               return_value={"success": True, "transcript": "synthetic", "provider": "mock"}) as stt:
        text = await _runner()._prepare_inbound_message_text(event=event, source=event.source, history=[])
    assert stt.call_count == int(accepted)
    assert ("not transcribed" not in text) is accepted


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [MessageType.AUDIO, MessageType.DOCUMENT])
async def test_real_synthetic_m4a_uses_shared_stt(tmp_path, kind):
    ffmpeg = _find_ffmpeg_binary()
    if not ffmpeg or not _find_ffprobe_binary():
        pytest.skip("ffmpeg and ffprobe are required for synthetic M4A")
    path = tmp_path / "synthetic.m4a"
    await asyncio.to_thread(
        subprocess.run, [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
                         "-t", "0.25", "-c:a", "aac", str(path)], check=True, capture_output=True, timeout=15,
    )
    event = _event(path, kind)
    with patch("speech.transcription.transcriber.transcribe_audio",
               return_value={"success": True, "transcript": "synthetic m4a", "provider": "mock"}) as stt:
        text = await _runner()._prepare_inbound_message_text(event=event, source=event.source, history=[])
    stt.assert_called_once_with(str(path), None, "gateway")
    assert '"synthetic m4a"' in text


@pytest.mark.asyncio
async def test_unreadable_cached_audio_never_calls_stt(tmp_path):
    path = tmp_path / "corrupt.m4a"
    path.write_bytes(b"synthetic invalid container")
    event = _event(path)
    with patch("speech.transcription.transcriber.transcribe_audio") as stt:
        text = await _runner()._prepare_inbound_message_text(event=event, source=event.source, history=[])
    stt.assert_not_called()
    assert "duration could not be verified" in text


@pytest.mark.parametrize("settings", [{}, {"stt": {"enabled": True}}])
def test_f00d0df_default_keeps_files_as_attachments(tmp_path, monkeypatch, settings):
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(settings))
    runner = _runner()
    event = _event(tmp_path / "item.m4a")
    for config in (GatewayConfig(), GatewayConfig.from_dict(settings), load_gateway_config(),
                   GatewayConfig.from_dict(DEFAULT_CONFIG)):
        runner.config = config
        assert runner._classify_inbound_media(event, False, runner=runner)[1:3] == ([], event.media_urls)
        assert runner._pending_event_audio_paths(event) == []


@pytest.mark.asyncio
@pytest.mark.platforms("posix")
@pytest.mark.parametrize("stage", ["primary", "fallback"])
async def test_file_deadline_reaps_command_and_notifies(tmp_path, stage):
    runner = _runner(transcribe_audio_files=True, audio_file_timeout_seconds=3)
    runner.config.stt_echo_transcripts = False
    adapter = AsyncMock()
    runner._delivery_adapter_for = lambda source: adapter
    path = tmp_path / "item.m4a"
    path.touch()
    event = _event(path)
    marker = tmp_path / "started"

    def stall(path, *args):
        command = (f'echo "$$ {{output_dir}}" > "{marker}"; i=0; '
                   'while [ "$i" -lt 150 ]; do echo . >&2; sleep 0.1; i=$((i+1)); done')
        if stage == "primary":
            return _transcribe_command_stt(path, "test", {"command": command, "timeout": 10}, {})
        with patch("speech.transcription.local._get_local_command_template", return_value=f"sh -c '{command}'"), patch(
            "speech.transcription.local._prepare_local_audio", return_value=(path, None),
        ):
            return _transcribe_local_command(path, "base", language="en")

    def reject(*args):
        time.sleep(1)
        return {"success": False}

    with patch("speech.transcription.audio._probe_audio_duration", return_value=1), patch(
        "speech.transcription.transcriber.transcribe_audio", side_effect=stall if stage == "primary" else reject,
    ), patch("speech.transcription.transcriber.transcribe_audio_local_fallback", side_effect=stall) as fallback:
        text, _ = await asyncio.wait_for(runner._transcribe_pending_audio_event_once(event), 7)
        await runner._transcribe_pending_audio_event_once(event)
    assert "could not be transcribed" in text
    assert fallback.call_count == int(stage == "fallback")
    adapter.send.assert_awaited_once()
    assert "Não foi possível transcrever" in adapter.send.call_args.args[1]
    pid, directory = marker.read_text().strip().split(" ", 1)
    for _ in range(250):
        if not Path(directory).exists():
            break
        await asyncio.sleep(0.02)
    assert not Path(directory).exists()
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid), 0)


@pytest.mark.asyncio
@pytest.mark.platforms("posix")
async def test_command_stderr_never_reaches_logs(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "item.m4a"
    path.touch()
    event = _event(path)
    runner = _runner()
    adapter = AsyncMock()
    runner._delivery_adapter_for = lambda source: adapter
    config = {"command": "echo PARTIAL_256 >&2; echo OUTPUT_256; exit 17"}

    def fail(path, *args):
        return _transcribe_command_stt(path, "test", config, {})

    with patch("speech.transcription.audio._probe_audio_duration", return_value=1), patch(
        "speech.transcription.transcriber.transcribe_audio", side_effect=fail,
    ), patch("speech.transcription.transcriber.transcribe_audio_local_fallback", return_value={"success": False}):
        await runner._prepare_inbound_message_text(event=event, source=event.source, history=[])
    adapter.send.assert_awaited_once()
    assert "exit=17" in caplog.text
    assert "PARTIAL_256" not in caplog.text and "OUTPUT_256" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["primary", "fallback"])
async def test_unresponsive_sdk_does_not_hold_next_turn(tmp_path, stage):
    runner = _runner(audio_file_timeout_seconds=0.3, echo_transcripts=False)
    adapter = AsyncMock()
    runner._delivery_adapter_for = lambda source: adapter
    release = threading.Event()
    started = threading.Event()

    def block(*args):
        started.set()
        release.wait()
        return {"success": False}

    primary = block if stage == "primary" else lambda *args: {"success": False}
    event = _event(tmp_path / "item.m4a")
    following = _event(tmp_path / "next.m4a")
    try:
        with patch("speech.transcription.audio._probe_audio_duration", return_value=1), patch(
            "speech.transcription.transcriber.transcribe_audio", side_effect=primary,
        ) as provider, patch("speech.transcription.transcriber.transcribe_audio_local_fallback", side_effect=block):
            await asyncio.wait_for(runner._transcribe_pending_audio_event_once(event), 3)
            assert started.is_set()
            adapter.send.assert_awaited_once()
            provider.side_effect = None
            provider.return_value = {"success": True, "transcript": "OK_256"}
            _, transcripts = await asyncio.wait_for(runner._transcribe_pending_audio_event_once(following), 3)
            assert transcripts == ["OK_256"]
    finally:
        release.set()
