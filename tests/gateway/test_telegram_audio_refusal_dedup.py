"""Rejected file audio must not represent an eligible voice note during deduplication."""

from unittest.mock import patch

import pytest

from gateway.platforms.base import merge_pending_message_event
from gateway.platforms.event import MessageType
from tests.gateway.test_telegram_audio_file_stt import _event, _runner


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [MessageType.AUDIO, MessageType.DOCUMENT])
@pytest.mark.parametrize("mode", ["idle", "pending"])
@pytest.mark.parametrize("file_first", [True, False])
@pytest.mark.parametrize("duration", [901, None])
async def test_refused_duplicate_keeps_voice_and_refusal(tmp_path, kind, mode, file_first, duration):
    file, voice = tmp_path / "file.m4a", tmp_path / "voice.ogg"
    file.write_bytes(b"synthetic identical media")
    voice.write_bytes(file.read_bytes())
    events = [_event(file, kind), _event(voice, MessageType.VOICE, "audio/ogg")]
    pending = {}
    for event in events if file_first else reversed(events):
        merge_pending_message_event(pending, "k", event)
    event, runner = pending["k"], _runner()
    with patch("speech.transcription.audio._probe_audio_duration", return_value=duration), patch(
        "speech.transcription.transcriber.transcribe_audio",
        return_value={"success": True, "transcript": "voice retained", "provider": "mock"},
    ) as stt:
        if mode == "pending":
            text, transcripts = await runner._transcribe_pending_audio_event_once(event)
            assert await runner._transcribe_pending_audio_event_once(event) == (text, transcripts)
            assert transcripts == ["voice retained"]
        else:
            text = await runner._prepare_inbound_message_text(event=event, source=event.source, history=[])
    stt.assert_called_once_with(str(voice), None, "gateway")
    assert '"voice retained"' in text
    assert "Audio file not transcribed" in text and str(file) in text
    assert ("15 minutes limit" if duration else "duration could not be verified") in text


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [MessageType.AUDIO, MessageType.DOCUMENT])
@pytest.mark.parametrize("duration", [901, None])
async def test_voice_merged_after_pending_refusal_is_transcribed_once(tmp_path, kind, duration):
    file, voice = tmp_path / "file.m4a", tmp_path / "voice.ogg"
    file.write_bytes(b"synthetic cached refusal")
    voice.write_bytes(file.read_bytes())
    pending, runner = {}, _runner()
    merge_pending_message_event(pending, "k", _event(file, kind))
    with patch("speech.transcription.audio._probe_audio_duration", return_value=duration), patch(
        "speech.transcription.transcriber.transcribe_audio",
        return_value={"success": True, "transcript": "late voice retained", "provider": "mock"},
    ) as stt:
        _, transcripts = await runner._transcribe_pending_audio_event_once(pending["k"])
        assert transcripts == [] and stt.call_count == 0
        merge_pending_message_event(pending, "k", _event(voice, MessageType.VOICE, "audio/ogg"))
        text, transcripts = await runner._transcribe_pending_audio_event_once(pending["k"])
        assert await runner._transcribe_pending_audio_event_once(pending["k"]) == (text, transcripts)
    stt.assert_called_once_with(str(voice), None, "gateway")
    assert transcripts == ["late voice retained"]
    assert "Audio file not transcribed" in text and str(file) in text


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [MessageType.AUDIO, MessageType.DOCUMENT])
@pytest.mark.parametrize("mode", ["idle", "pending"])
async def test_eligible_file_and_voice_still_share_one_transcription(tmp_path, kind, mode):
    file, voice = tmp_path / "file.m4a", tmp_path / "voice.ogg"
    file.write_bytes(b"synthetic eligible identical media")
    voice.write_bytes(file.read_bytes())
    pending = {}
    for event in (_event(file, kind), _event(voice, MessageType.VOICE, "audio/ogg")):
        merge_pending_message_event(pending, "k", event)
    event, runner = pending["k"], _runner()
    with patch("speech.transcription.audio._probe_audio_duration", return_value=900), patch(
        "speech.transcription.transcriber.transcribe_audio",
        return_value={"success": True, "transcript": "one eligible transcript", "provider": "mock"},
    ) as stt:
        if mode == "pending":
            text, _ = await runner._transcribe_pending_audio_event_once(event)
            await runner._transcribe_pending_audio_event_once(event)
        else:
            text = await runner._prepare_inbound_message_text(event=event, source=event.source, history=[])
    assert stt.call_count == 1
    assert text.count('"one eligible transcript"') == 1
    assert "not transcribed" not in text
