"""Google Gemini / AI Studio image generation backend.

Uses a Google AI Studio API key from ``GOOGLE_API_KEY`` or ``GEMINI_API_KEY``
and calls Gemini image-capable ``generateContent`` models. Output inline image
bytes are saved under ``$HERMES_HOME/cache/images/``.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from agent.image_gen_provider import (
    DEFAULT_ASPECT_RATIO,
    ImageGenProvider,
    error_response,
    resolve_aspect_ratio,
    save_b64_image,
    success_response,
)

logger = logging.getLogger(__name__)

_MODELS: Dict[str, Dict[str, Any]] = {
    "gemini-2.5-flash-image": {
        "display": "Gemini 2.5 Flash Image",
        "speed": "fast",
        "strengths": "Google AI Studio image generation, fast iteration",
        "price": "Google AI Studio billing",
    },
    "gemini-3-pro-image-preview": {
        "display": "Gemini 3 Pro Image Preview",
        "speed": "slower",
        "strengths": "Higher reasoning/prompt adherence, preview model",
        "price": "Google AI Studio billing",
    },
    "gemini-3.1-flash-image-preview": {
        "display": "Gemini 3.1 Flash Image Preview",
        "speed": "fast",
        "strengths": "Newer flash image preview model",
        "price": "Google AI Studio billing",
    },
}

DEFAULT_MODEL = "gemini-2.5-flash-image"

_ASPECT_HINTS = {
    "landscape": "Use a 16:9 landscape composition.",
    "square": "Use a 1:1 square composition.",
    "portrait": "Use a 9:16 vertical portrait composition.",
}


def _load_config() -> Dict[str, Any]:
    try:
        from hermes_cli.config import load_config

        cfg = load_config()
        section = cfg.get("image_gen") if isinstance(cfg, dict) else None
        return section if isinstance(section, dict) else {}
    except Exception as exc:  # pragma: no cover - defensive config fallback
        logger.debug("Could not load image_gen config: %s", exc)
        return {}


def _api_key() -> Optional[str]:
    return os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")


def _resolve_model() -> Tuple[str, Dict[str, Any]]:
    env_model = os.environ.get("GEMINI_IMAGE_MODEL")
    if env_model in _MODELS:
        return env_model, _MODELS[env_model]

    cfg = _load_config()
    gemini_cfg = cfg.get("gemini") if isinstance(cfg.get("gemini"), dict) else {}
    candidate = None
    if isinstance(gemini_cfg, dict):
        value = gemini_cfg.get("model")
        if isinstance(value, str) and value in _MODELS:
            candidate = value
    if candidate is None:
        top = cfg.get("model")
        if isinstance(top, str) and top in _MODELS:
            candidate = top
    if candidate is not None:
        return candidate, _MODELS[candidate]
    return DEFAULT_MODEL, _MODELS[DEFAULT_MODEL]


class GeminiImageGenProvider(ImageGenProvider):
    @property
    def name(self) -> str:
        return "gemini"

    @property
    def display_name(self) -> str:
        return "Google Gemini / AI Studio"

    def is_available(self) -> bool:
        return bool(_api_key())

    def list_models(self) -> List[Dict[str, Any]]:
        return [{"id": model_id, **meta} for model_id, meta in _MODELS.items()]

    def default_model(self) -> Optional[str]:
        return DEFAULT_MODEL

    def get_setup_schema(self) -> Dict[str, Any]:
        return {
            "name": "Google Gemini / AI Studio",
            "badge": "paid",
            "tag": "Image generation via GOOGLE_API_KEY or GEMINI_API_KEY",
            "env_vars": [
                {
                    "key": "GOOGLE_API_KEY",
                    "prompt": "Google AI Studio API key",
                    "url": "https://aistudio.google.com/app/apikey",
                },
                {
                    "key": "GEMINI_API_KEY",
                    "prompt": "Google AI Studio API key (alias)",
                    "url": "https://aistudio.google.com/app/apikey",
                },
            ],
        }

    def generate(
        self,
        prompt: str,
        aspect_ratio: str = DEFAULT_ASPECT_RATIO,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        prompt = (prompt or "").strip()
        aspect = resolve_aspect_ratio(aspect_ratio)
        if not prompt:
            return error_response(
                error="Prompt is required and must be a non-empty string",
                error_type="invalid_argument",
                provider="gemini",
                aspect_ratio=aspect,
            )

        key = _api_key()
        if not key:
            return error_response(
                error="GOOGLE_API_KEY or GEMINI_API_KEY not set in the Hermes environment.",
                error_type="auth_required",
                provider="gemini",
                aspect_ratio=aspect,
            )

        model_id, _meta = _resolve_model()
        aspect_hint = _ASPECT_HINTS.get(aspect, _ASPECT_HINTS[DEFAULT_ASPECT_RATIO])
        full_prompt = f"{prompt}\n\n{aspect_hint}"

        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": full_prompt}],
                }
            ],
            "generationConfig": {
                "responseModalities": ["IMAGE", "TEXT"],
            },
        }
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            + urllib.parse.quote(model_id, safe="")
            + ":generateContent"
        )
        # The key travels in a header, never in the query string: a URL reaches
        # proxy logs and traceback frames, and this endpoint accepts either form.
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode(errors="ignore").replace(key, "[REDACTED]")
            logger.debug("Gemini image generation HTTP error", exc_info=True)
            return error_response(
                error=f"Gemini image generation failed with HTTP {exc.code}: {raw[:600]}",
                error_type="api_error",
                provider="gemini",
                model=model_id,
                prompt=prompt,
                aspect_ratio=aspect,
            )
        except Exception as exc:
            logger.debug("Gemini image generation failed", exc_info=True)
            return error_response(
                error=f"Gemini image generation failed: {exc}",
                error_type="api_error",
                provider="gemini",
                model=model_id,
                prompt=prompt,
                aspect_ratio=aspect,
            )

        image_b64 = None
        mime_type = "image/png"
        text_parts = []
        for cand in payload.get("candidates", []) or []:
            content = cand.get("content") or {}
            for part in content.get("parts", []) or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    image_b64 = inline.get("data")
                    mime_type = inline.get("mimeType") or inline.get("mime_type") or mime_type
                    break
                if isinstance(part.get("text"), str):
                    text_parts.append(part["text"])
            if image_b64:
                break

        if not image_b64:
            return error_response(
                error="Gemini returned no inline image data" + (f": {' '.join(text_parts)[:300]}" if text_parts else ""),
                error_type="empty_response",
                provider="gemini",
                model=model_id,
                prompt=prompt,
                aspect_ratio=aspect,
            )

        extension = "jpg" if "jpeg" in mime_type.lower() or "jpg" in mime_type.lower() else "png"
        try:
            saved_path = save_b64_image(image_b64, prefix=f"gemini_{model_id}", extension=extension)
        except Exception as exc:
            return error_response(
                error=f"Could not save Gemini image to cache: {exc}",
                error_type="io_error",
                provider="gemini",
                model=model_id,
                prompt=prompt,
                aspect_ratio=aspect,
            )

        return success_response(
            image=str(saved_path),
            model=model_id,
            prompt=prompt,
            aspect_ratio=aspect,
            provider="gemini",
            extra={"mime_type": mime_type},
        )


def register(ctx) -> None:
    ctx.register_image_gen_provider(GeminiImageGenProvider())
