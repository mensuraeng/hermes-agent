"""Archive delivery and profile isolation contracts for the read-only audit."""
import pytest

from agent import secret_scope as ss
from gateway.config import PlatformConfig
from gateway.platforms.base import MessageType
from plugins.platforms.whatsapp.adapter import WhatsAppAdapter, _bridge_config_fingerprint


def test_audit_env_is_scoped_and_fingerprinted(tmp_path, monkeypatch):
    monkeypatch.setenv("WHATSAPP_READONLY_AUDIT_PATH", "/default/feed.jsonl")
    monkeypatch.setenv("WHATSAPP_AUDIT_AUDIO_DIR", "/default/audio")
    monkeypatch.setenv("WHATSAPP_READONLY_AUDIT_ENABLED", "false")
    profile = tmp_path / "secondary"
    profile.mkdir()
    (profile / ".env").write_text("WHATSAPP_READONLY_AUDIT_ENABLED=true\n")
    ss.set_multiplex_active(True)
    token = ss.set_secret_scope(ss.build_profile_secret_scope(profile))
    try:
        adapter = WhatsAppAdapter(PlatformConfig(enabled=True, extra={"session_path": str(profile / "session")}))
        env = adapter._bridge_env()
        assert env["WHATSAPP_READONLY_AUDIT_PATH"] == str(profile / "session/readonly-messages.jsonl")
        assert env["WHATSAPP_READONLY_AUDIT_ENABLED"] == "true"
        assert "WHATSAPP_AUDIT_AUDIO_DIR" not in env
        for key in ("WHATSAPP_READONLY_AUDIT_PATH", "WHATSAPP_READONLY_AUDIT_ENABLED", "WHATSAPP_AUDIT_AUDIO_DIR",
                    "WHATSAPP_AUDIT_MEDIA_DIR", "WHATSAPP_AUDIT_MEDIA_MAX_BYTES"):
            assert _bridge_config_fingerprint(env) != _bridge_config_fingerprint({**env, key: "changed"})
    finally:
        ss.reset_secret_scope(token)
        ss.set_multiplex_active(False)


def test_managed_archive_config_reaches_child_argv_and_profile_env(tmp_path, monkeypatch):
    adapter = WhatsAppAdapter(PlatformConfig(enabled=True, extra={
        "session_path": str(tmp_path / "session"), "audit_media_dir": str(tmp_path / "archive"),
        "audit_media_max_bytes": 123, "readonly_audit_path": str(tmp_path / "audit.jsonl"),
        "audit_audio_transcribe": False,
    }))
    monkeypatch.setenv("WHATSAPP_AUDIT_AUDIO_DIR", "/launch/audio")
    env = adapter._bridge_env()
    assert env["WHATSAPP_AUDIT_MEDIA_DIR"] == str(tmp_path / "archive")
    assert env["WHATSAPP_AUDIT_MEDIA_MAX_BYTES"] == "123"
    assert env["WHATSAPP_READONLY_AUDIT_PATH"] == str(tmp_path / "audit.jsonl")
    assert "WHATSAPP_AUDIT_AUDIO_DIR" not in env
    argv = adapter._bridge_argv("node", env)
    assert argv[argv.index("--audit-media-dir") + 1] == str(tmp_path / "archive")
    assert argv[argv.index("--audit-media-max-bytes") + 1] == "123"


def test_fingerprint_detects_loaded_module_changes(tmp_path):
    adapter = WhatsAppAdapter(PlatformConfig(enabled=True, extra={"bridge_script": str(tmp_path / "bridge.js")}))
    (tmp_path / "bridge.js").write_text("// fixture")
    helper = tmp_path / "helper.mjs"
    helper.write_text("// initial")
    previous = adapter._bridge_package_hash()
    helper.write_text("// replacement")
    assert adapter._bridge_package_hash() != previous


@pytest.mark.asyncio
async def test_real_collector_accepts_archived_bytes_copied_into_profile_caches(tmp_path, monkeypatch, capsys):
    from hermes_constants import set_hermes_home_override, reset_hermes_home_override
    from plugins.platforms.whatsapp.adapter import _cache_dirs
    token = set_hermes_home_override(str(tmp_path))
    try:
        adapter = WhatsAppAdapter(PlatformConfig(enabled=True))
        _, audio, _, docs = _cache_dirs()
        for directory, extension, kind, mime in ((docs, ".pdf", MessageType.DOCUMENT, "application/pdf"),
                                                 (audio, ".ogg", MessageType.AUDIO, "audio/ogg")):
            directory.mkdir(parents=True, exist_ok=True)
            file = directory / ("synthetic" + extension)
            file.write_bytes(b"synthetic")
            urls, types = await adapter._collect_bridge_media({"mediaUrls": [str(file)], "mime": mime}, kind)
            assert urls == [str(file)]
            assert types == [mime]
        assert str(tmp_path) not in capsys.readouterr().out
    finally:
        reset_hermes_home_override(token)
