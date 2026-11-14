"""Synthetic regression probes; never call the real security CLI."""
import json
import subprocess
from unittest.mock import Mock
import pytest

from agent import anthropic_credentials as ac

pytestmark = pytest.mark.allow_macos_keychain


def decode(line):
    return json.loads(bytes.fromhex(line.split(" -X ", 1)[1].strip()))


def test_oversized_line_rejected_before_transport():
    payload = {"mcpOAuth": {"padding": "x" * 3000}, "claudeAiOauth": {"refreshToken": "synthetic-old"}}
    with pytest.raises(ValueError, match="4000"):
        ac._keychain_mirror_command("test-user", payload)


def test_large_payload_mirrors_valid_compact_oauth(monkeypatch):
    original = {"mcpOAuth": {"padding": "x" * 3000}, "claudeAiOauth": {
        "accessToken": "synthetic-old-access", "refreshToken": "synthetic-old",
        "scopes": ["user:inference"], "subscriptionType": "test"}}
    state = {"item": ("test-user", original)}
    writes = []
    monkeypatch.setattr(ac.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(ac, "_find_claude_code_keychain_item", lambda: state["item"])
    def transport(argv, **kwargs):
        assert argv == ["security", "-i"]
        line = kwargs["input"]
        # Reproduce security's finite input line; parse only what survives.
        raw = line[:4095].split(" -X ", 1)[1].strip()
        try:
            stored = json.loads(bytes.fromhex(raw))
        except ValueError:
            stored = None
        writes.append(line)
        state["item"] = ("test-user", stored) if stored else None
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(ac.subprocess, "run", transport)
    ac._mirror_claude_code_credentials_to_keychain("synthetic-new", "synthetic-refresh", 999,
                                                 spent_refresh_token="synthetic-old")
    assert writes and all(len(line.encode("utf-8")) <= 4000 for line in writes)
    assert state["item"] == ("test-user", {"claudeAiOauth": {
        "accessToken": "synthetic-new", "refreshToken": "synthetic-refresh", "expiresAt": 999,
        "scopes": ["user:inference"], "subscriptionType": "test"}})
    assert original["claudeAiOauth"]["refreshToken"] == "synthetic-old"


@pytest.mark.parametrize("first_read", [None, ("test-user", {"claudeAiOauth": {"refreshToken": "old"}})])
def test_failed_readback_repairs_with_bounded_compact_payload(monkeypatch, caplog, first_read):
    original = {"claudeAiOauth": {"refreshToken": "old"}, "mcpOAuth": {"keep": "small"}}
    expected = {"claudeAiOauth": {"accessToken": "new", "refreshToken": "next", "expiresAt": 1}}
    reads = iter([("test-user", original), first_read, ("test-user", expected)])
    monkeypatch.setattr(ac.platform, "system", lambda: "Darwin")
    find = Mock(side_effect=lambda: next(reads))
    monkeypatch.setattr(ac, "_find_claude_code_keychain_item", find)
    run = Mock(return_value=subprocess.CompletedProcess(["security", "-i"], 0, "", ""))
    monkeypatch.setattr(ac.subprocess, "run", run)
    ac._mirror_claude_code_credentials_to_keychain("new", "next", 1, spent_refresh_token="old")
    assert find.call_count == 3
    assert run.call_count == 2
    assert decode(run.call_args.kwargs["input"]) == expected
    assert "read-back" in caplog.text


def setup(monkeypatch, original, after):
    monkeypatch.setattr(ac.platform, "system", lambda: "Darwin")
    find = Mock(side_effect=[("test-user", original), *after])
    monkeypatch.setattr(ac, "_find_claude_code_keychain_item", find)
    run = Mock(return_value=subprocess.CompletedProcess(["security", "-i"], 0, "", ""))
    monkeypatch.setattr(ac.subprocess, "run", run)
    return find, run


def test_small_payload_keeps_mcp_and_checks_exact_readback(monkeypatch):
    original = {"claudeAiOauth": {"refreshToken": "old", "scopes": ["user:inference"]}, "mcpOAuth": {"small": True}}
    expected = ac._merge_keychain_credential_payload(original, "new", "next", 1)
    find, run = setup(monkeypatch, original, [("test-user", expected)])
    ac._mirror_claude_code_credentials_to_keychain("new", "next", 1, spent_refresh_token="old")
    assert find.call_count == 2 and run.call_count == 1
    assert decode(run.call_args.kwargs["input"]) == expected


@pytest.mark.parametrize("after", [("different-account", {}), ("test-user", {"claudeAiOauth": {"refreshToken": "another-login"}})])
def test_readback_never_repairs_over_foreign_login(monkeypatch, after):
    find, run = setup(monkeypatch, {"claudeAiOauth": {"refreshToken": "old"}}, [after])
    ac._mirror_claude_code_credentials_to_keychain("new", "next", 1, spent_refresh_token="old")
    assert run.call_count == 1 and find.call_count == 2


def test_oversized_oauth_alone_skips_without_secrets_in_log(monkeypatch, caplog):
    _find, run = setup(monkeypatch, {"claudeAiOauth": {"refreshToken": "old"}}, [])
    ac._mirror_claude_code_credentials_to_keychain("SYNTHETIC-SECRET" * 500, "next", 1, spent_refresh_token="old")
    run.assert_not_called()
    assert "skipped" in caplog.text and "SYNTHETIC-SECRET" not in caplog.text


def test_persistent_bad_readback_has_bounded_retry_and_error(monkeypatch, caplog):
    find, run = setup(monkeypatch, {"claudeAiOauth": {"refreshToken": "old"}}, [None, None])
    ac._mirror_claude_code_credentials_to_keychain("new", "next", 1, spent_refresh_token="old")
    assert run.call_count == 2 and find.call_count == 3
    assert "unverified after compact retry" in caplog.text


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired(["security"], 10, output="SYNTHETIC-SECRET"), OSError("SYNTHETIC-SECRET")])
def test_transport_errors_never_log_secret(monkeypatch, caplog, error):
    _find, run = setup(monkeypatch, {"claudeAiOauth": {"refreshToken": "old"}}, [])
    run.side_effect = error
    ac._mirror_claude_code_credentials_to_keychain("new", "next", 1, spent_refresh_token="old")
    assert "skipped" in caplog.text and "SYNTHETIC-SECRET" not in caplog.text


def test_limit_includes_unicode_account_bytes():
    payload = {"claudeAiOauth": {"refreshToken": "synthetic"}}
    with pytest.raises(ValueError):
        ac._keychain_mirror_command("ü" * 2000, payload)
