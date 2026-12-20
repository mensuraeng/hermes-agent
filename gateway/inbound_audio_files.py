"""Telegram file-audio admission to the existing voice transcription pipeline."""

from __future__ import annotations

import asyncio
import math

from gateway.config import Platform
from gateway.platforms.event import MessageType, attachment_message_type
from speech.transcription import audio as stt_audio


def is_audio_file(event, index: int) -> bool:
    """Only Telegram AUDIO and audio/* DOCUMENT attachments opt into file STT."""
    if event.source.platform != Platform.TELEGRAM:
        return False
    kind = attachment_message_type(event, index)
    mime = event.media_types[index].lower() if index < len(event.media_types) else ""
    return kind in {MessageType.AUDIO, MessageType.DOCUMENT} and (
        mime.startswith("audio/") or (kind == MessageType.AUDIO and not mime)
    )


def file_stt_enabled(runner) -> bool:
    config = getattr(runner, "config", None)
    return getattr(config, "stt_enabled", True) and getattr(config, "stt_transcribe_audio_files", False)


async def guard_audio_files(runner, event, paths: list[str], memo: dict) -> set[str]:
    """Seed refusals before shared STT can consume a clip, including pending-turn handoffs.

    Probe the cached bytes rather than trusting Telegram's optional duration metadata. An unknown
    duration cannot establish the 15-minute budget, so it stays an attachment without STT.
    """
    if not file_stt_enabled(runner):
        return set()
    files = {path for i, path in enumerate(event.media_urls or []) if is_audio_file(event, i)}
    for path in paths:
        if path not in files or path in memo:
            continue
        duration = await asyncio.to_thread(stt_audio._probe_audio_duration, path)
        if duration is None or not math.isfinite(duration) or duration <= 0:
            reason = "duration could not be verified; send a readable audio file of at most 15 minutes"
        elif duration > 15 * 60:
            reason = "exceeds the 15 minutes limit; split it into shorter clips"
        else:
            continue
        agent_path = runner._agent_audio_path(path)
        memo[path] = (None, f"[Audio file not transcribed: {reason}.]\n[User sent audio: {agent_path}]")
    return files
