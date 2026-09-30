#!/usr/bin/env python3
"""Tests for the Gemini image generation provider."""

from __future__ import annotations

import base64
import io
import json
import urllib.error
from unittest.mock import MagicMock, patch

import pytest

from plugins.image_gen.gemini import DEFAULT_MODEL, GeminiImageGenProvider


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


API_KEY = "test-key-12345"


@pytest.fixture(autouse=True)
def _fake_api_key(monkeypatch):
    """Provide GOOGLE_API_KEY and clear the alternate name."""
    monkeypatch.setenv("GOOGLE_API_KEY", API_KEY)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_IMAGE_MODEL", raising=False)


@pytest.fixture(autouse=True)
def _no_config(monkeypatch):
    """Keep the provider off any on-disk Hermes config."""
    monkeypatch.setattr("plugins.image_gen.gemini._load_config", lambda: {})


def _inline_image_response(data: bytes = b"\x89PNG\r\n\x1a\n", mime: str = "image/png"):
    """A urlopen context manager yielding one inline image part."""
    payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "inlineData": {
                                "data": base64.b64encode(data).decode(),
                                "mimeType": mime,
                            }
                        }
                    ]
                }
            }
        ]
    }
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode()
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__ = MagicMock(return_value=False)
    return resp


# ---------------------------------------------------------------------------
# Provider surface
# ---------------------------------------------------------------------------


class TestGeminiImageGenProvider:
    def test_identity_and_models(self):
        provider = GeminiImageGenProvider()
        assert provider.name == "gemini"
        assert provider.default_model() == DEFAULT_MODEL
        ids = [m["id"] for m in provider.list_models()]
        assert DEFAULT_MODEL in ids

    def test_available_only_with_a_key(self, monkeypatch):
        provider = GeminiImageGenProvider()
        assert provider.is_available() is True
        monkeypatch.delenv("GOOGLE_API_KEY")
        assert provider.is_available() is False
        # The alternate env name is honoured too.
        monkeypatch.setenv("GEMINI_API_KEY", API_KEY)
        assert provider.is_available() is True


# ---------------------------------------------------------------------------
# generate()
# ---------------------------------------------------------------------------


class TestGenerate:
    def test_empty_prompt_is_rejected_without_a_request(self):
        with patch("urllib.request.urlopen") as urlopen:
            result = GeminiImageGenProvider().generate("   ")
        assert result["success"] is False
        assert result["error_type"] == "invalid_argument"
        urlopen.assert_not_called()

    def test_missing_key_is_reported_as_auth_required(self, monkeypatch):
        monkeypatch.delenv("GOOGLE_API_KEY")
        with patch("urllib.request.urlopen") as urlopen:
            result = GeminiImageGenProvider().generate("a cat")
        assert result["error_type"] == "auth_required"
        urlopen.assert_not_called()

    def test_inline_image_is_saved_and_returned(self, tmp_path):
        saved = tmp_path / "gemini_out.png"
        with patch("urllib.request.urlopen", return_value=_inline_image_response()), \
             patch("plugins.image_gen.gemini.save_b64_image", return_value=saved) as save:
            result = GeminiImageGenProvider().generate("a cat", aspect_ratio="square")
        assert result["success"] is True
        assert result["image"] == str(saved)
        assert result["provider"] == "gemini"
        save.assert_called_once()

    def test_api_key_travels_in_a_header_not_the_url(self):
        """The key must never reach the query string: URLs land in proxy logs
        and traceback frames, which is how an image request leaks a credential.
        """
        with patch("urllib.request.urlopen", return_value=_inline_image_response()), \
             patch("plugins.image_gen.gemini.save_b64_image", return_value="/tmp/x.png"):
            with patch("urllib.request.Request", wraps=urllib.request.Request) as request:
                GeminiImageGenProvider().generate("a cat")

        url = request.call_args.args[0]
        headers = request.call_args.kwargs["headers"]
        assert API_KEY not in url
        assert "key=" not in url
        assert headers["x-goog-api-key"] == API_KEY

    def test_response_without_inline_data_is_an_empty_response(self):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"candidates": []}).encode()
        resp.__enter__ = MagicMock(return_value=resp)
        resp.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=resp):
            result = GeminiImageGenProvider().generate("a cat")
        assert result["success"] is False
        assert result["error_type"] == "empty_response"

    def test_http_error_body_never_echoes_the_key(self):
        body = f"quota exceeded for key {API_KEY}".encode()
        err = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com/", 429, "Too Many Requests", {}, io.BytesIO(body)
        )
        with patch("urllib.request.urlopen", side_effect=err):
            result = GeminiImageGenProvider().generate("a cat")
        assert result["error_type"] == "api_error"
        assert API_KEY not in result["error"]
        assert "[REDACTED]" in result["error"]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
