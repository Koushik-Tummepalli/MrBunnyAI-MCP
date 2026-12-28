"""Async HTTP client integrating directly with the real MrBunny-AI_V3 backend."""

from __future__ import annotations

import base64
import binascii
import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

from .config import Settings
from .errors import (
    AuthenticationError,
    AuthorizationError,
    BackendError,
    FeatureDisabledError,
    RateLimitError,
    ValidationError,
)

logger = logging.getLogger("mrbunny_mcp.client")

WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
WIKIPEDIA_ARTICLE_PREFIX = "https://en.wikipedia.org/wiki/"
WIKIPEDIA_USER_AGENT = "MrBunnyAI-MCP/0.1 (https://github.com/Koushik-Tummepalli/MrBunnyAI-MCP)"

MAX_CHAT_MESSAGES = 32
MAX_MESSAGE_CHARS = 8000
MAX_TOTAL_TEXT_CHARS = 24000
MAX_BACKPACK_MEMORY_CHARS = 6000
MAX_IMAGE_PROMPT_CHARS = 1200
MAX_MUSIC_PROMPT_CHARS = 1000
MAX_OCR_IMAGE_BYTES = 5 * 1024 * 1024
MAX_OCR_BASE64_CHARS = 7_000_000
MAX_DATA_IMAGE_BASE64_CHARS = 6_000_000

_TASK_ID_RE = re.compile(r"^[\w-]{4,160}$")
_DATA_IMAGE_RE = re.compile(r"^data:image/(?:png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)$", re.IGNORECASE)
_BASE64_ONLY_RE = re.compile(r"^[A-Za-z0-9+/=]+$")


def _detect_image_format(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return None


def _strip_and_validate_image_base64(raw_image: str) -> str:
    """Validate an image payload (raw base64 or data URL) and return raw base64."""
    cleaned = raw_image.strip()
    if not cleaned:
        raise ValidationError("Provide a base64-encoded image.")

    match = _DATA_IMAGE_RE.match(cleaned)
    if match:
        cleaned = match.group(1)
    elif cleaned.lower().startswith("data:"):
        raise ValidationError("Only PNG, JPEG, WEBP, or GIF image data URLs are supported.")

    cleaned = "".join(cleaned.split())
    if len(cleaned) > MAX_OCR_BASE64_CHARS or not _BASE64_ONLY_RE.match(cleaned):
        raise ValidationError("Provide a valid base64-encoded image under 5 MB.")

    try:
        decoded = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationError("The supplied image is not valid base64 data.") from exc

    if not decoded or len(decoded) > MAX_OCR_IMAGE_BYTES:
        raise ValidationError("Image must be non-empty and under 5 MB.")
    if _detect_image_format(decoded) is None:
        raise ValidationError("Unsupported image format. Use PNG, JPEG, WEBP, or GIF.")
    return cleaned


def _safe_error_message(response: httpx.Response, fallback: str) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            msg = payload.get("error")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()[:300]
    except ValueError:
        pass
    return fallback


def _raise_for_backend_status(response: httpx.Response, action: str) -> None:
    status = response.status_code
    if 200 <= status < 300:
        return
    message = _safe_error_message(response, f"MrBunnyAI backend failed during {action}.")
    if status == 400:
        raise ValidationError(message, status_code=400)
    if status == 401:
        raise AuthenticationError(message, status_code=401)
    if status == 403:
        raise AuthorizationError(message, status_code=403)
    if status == 413:
        raise ValidationError(message, status_code=413)
    if status == 429:
        raise RateLimitError(message, status_code=429)
    if status == 503:
        raise FeatureDisabledError(message, status_code=503)
    raise BackendError(message, status_code=502)


class MrBunnyClient:
    """Client for the MrBunny-AI_V3 Vercel API and Wikipedia API."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._external_client = http_client

    def _client(self, timeout: float) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        return httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
        )

    async def _post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        firebase_id_token: str = "",
        timeout: float,
        action: str,
    ) -> dict[str, Any]:
        url = f"{self.settings.mrbunny_api_base_url}{path}"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if firebase_id_token:
            headers["Authorization"] = f"Bearer {firebase_id_token}"
        client = self._client(timeout)
        owns = self._external_client is None
        try:
            response = await client.post(url, json=payload, headers=headers, timeout=timeout)
        except httpx.TimeoutException as exc:
            logger.warning("Timeout calling MrBunnyAI %s", path)
            raise BackendError(f"MrBunnyAI timed out during {action}. Please try again.") from exc
        except httpx.HTTPError as exc:
            logger.warning("HTTP error calling MrBunnyAI %s: %s", path, type(exc).__name__)
            raise BackendError(f"Could not reach the MrBunnyAI backend during {action}.") from exc
        finally:
            if owns:
                await client.aclose()

        _raise_for_backend_status(response, action)
        try:
            data = response.json()
        except ValueError as exc:
            raise BackendError(f"MrBunnyAI returned invalid JSON during {action}.") from exc
        if not isinstance(data, dict):
            raise BackendError(f"MrBunnyAI returned an unexpected response during {action}.")
        return data

    async def ask_mrbunny(
        self,
        *,
        question: str,
        firebase_id_token: str = "",
        history: list[dict[str, str]] | None = None,
        wikipedia_search: bool = False,
        backpack_memory: str = "",
        time_zone: str = "",
    ) -> dict[str, Any]:
        """Call POST /api/chat on the real MrBunnyAI backend."""
        clean_question = question.strip()
        if not clean_question or len(clean_question) > MAX_MESSAGE_CHARS:
            raise ValidationError(f"Question must be between 1 and {MAX_MESSAGE_CHARS} characters.")

        clean_backpack = backpack_memory.strip()
        if len(clean_backpack) > MAX_BACKPACK_MEMORY_CHARS:
            raise ValidationError(
                f"backpack_memory must be {MAX_BACKPACK_MEMORY_CHARS} characters or less."
            )

        messages: list[dict[str, str]] = []
        total_chars = 0
        for item in history or []:
            role = item.get("role")
            content = str(item.get("content", "")).strip()
            if role not in {"user", "assistant"}:
                raise ValidationError("History message roles must be 'user' or 'assistant'.")
            if not content or len(content) > MAX_MESSAGE_CHARS:
                raise ValidationError(
                    f"Each history message must be between 1 and {MAX_MESSAGE_CHARS} characters."
                )
            total_chars += len(content)
            messages.append({"role": role, "content": content})

        messages.append({"role": "user", "content": clean_question})
        total_chars += len(clean_question)

        if len(messages) > MAX_CHAT_MESSAGES:
            raise ValidationError(f"A maximum of {MAX_CHAT_MESSAGES} messages may be sent.")
        if total_chars > MAX_TOTAL_TEXT_CHARS:
            raise ValidationError(
                f"Conversation exceeds the {MAX_TOTAL_TEXT_CHARS}-character limit."
            )

        payload: dict[str, Any] = {
            "messages": messages,
            "wikipediaSearch": bool(wikipedia_search),
        }
        if clean_backpack:
            payload["backpackMemory"] = clean_backpack
        if time_zone.strip():
            payload["clientTime"] = {"timeZone": time_zone.strip()[:80]}

        data = await self._post_json(
            "/api/chat",
            payload,
            firebase_id_token=firebase_id_token,
            timeout=self.settings.request_timeout_seconds,
            action="chat",
        )
        reply = data.get("reply")
        if not isinstance(reply, str) or not reply.strip():
            raise BackendError("MrBunnyAI returned an empty reply.")

        raw_sources = data.get("sources")
        sources: list[dict[str, str]] = []
        if isinstance(raw_sources, list):
            for src in raw_sources[:5]:
                if isinstance(src, dict):
                    title = str(src.get("title", "")).strip()[:180]
                    url = str(src.get("url", "")).strip()
                    if title and url.startswith(WIKIPEDIA_ARTICLE_PREFIX):
                        sources.append({"title": title, "url": url})

        return {"reply": reply.strip(), "sources": sources}

    async def search_wikipedia(self, query: str, *, limit: int = 3) -> list[dict[str, str]]:
        """Query English Wikipedia using the exact MediaWiki API flow from api/chat.js."""
        clean_query = query.strip()
        if not clean_query or len(clean_query) > 300:
            raise ValidationError("Wikipedia query must be between 1 and 300 characters.")
        bounded_limit = max(1, min(int(limit), 5))

        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": clean_query,
            "gsrnamespace": "0",
            "gsrlimit": str(bounded_limit),
            "prop": "extracts|info",
            "exintro": "1",
            "explaintext": "1",
            "inprop": "url",
            "format": "json",
            "formatversion": "2",
        }
        client = self._client(self.settings.wikipedia_timeout_seconds)
        owns = self._external_client is None
        try:
            response = await client.get(
                WIKIPEDIA_API_URL,
                params=params,
                headers={
                    "User-Agent": WIKIPEDIA_USER_AGENT,
                    "Api-User-Agent": WIKIPEDIA_USER_AGENT,
                },
                timeout=self.settings.wikipedia_timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            logger.warning("Wikipedia request timed out")
            raise BackendError("Wikipedia search timed out. Please try again.") from exc
        except httpx.HTTPError as exc:
            logger.warning("Wikipedia HTTP error: %s", type(exc).__name__)
            raise BackendError("Could not reach Wikipedia right now.") from exc
        finally:
            if owns:
                await client.aclose()

        if response.status_code == 429:
            raise RateLimitError("Wikipedia temporarily rate-limited this request.")
        if response.status_code != 200:
            raise BackendError("Wikipedia search failed.")

        try:
            data = response.json()
        except ValueError as exc:
            raise BackendError("Wikipedia returned an invalid response.") from exc

        pages = data.get("query", {}).get("pages", [])
        if not isinstance(pages, list):
            return []

        ordered = sorted(
            (p for p in pages if isinstance(p, dict)),
            key=lambda p: p.get("index", 0),
        )
        results: list[dict[str, str]] = []
        for page in ordered:
            extract = " ".join(str(page.get("extract") or "").split())[:2600]
            if not extract:
                continue
            title = str(page.get("title") or "Wikipedia article")[:180]
            full_url = page.get("fullurl")
            if isinstance(full_url, str) and full_url.startswith(WIKIPEDIA_ARTICLE_PREFIX):
                url = full_url
            else:
                url = WIKIPEDIA_ARTICLE_PREFIX + quote(title.replace(" ", "_"), safe="()_-,.")
            results.append({"title": title, "url": url, "extract": extract})
            if len(results) >= bounded_limit:
                break
        return results

    async def extract_text_from_image(
        self,
        *,
        image_base64: str,
        firebase_id_token: str,
    ) -> dict[str, str]:
        """Call POST /api/ocr on the real MrBunnyAI backend."""
        if not self.settings.ocr_enabled:
            raise FeatureDisabledError(
                "OCR is currently disabled because OCR_API_KEY is not configured "
                "on the MrBunnyAI backend (set MRBUNNY_OCR_ENABLED=true once configured)."
            )
        clean_b64 = _strip_and_validate_image_base64(image_base64)
        data = await self._post_json(
            "/api/ocr",
            {"image": clean_b64},
            firebase_id_token=firebase_id_token,
            timeout=self.settings.media_timeout_seconds,
            action="OCR text extraction",
        )
        text = data.get("text")
        if not isinstance(text, str):
            raise BackendError("OCR service returned an unexpected response.")
        return {"text": text[:16000]}

    async def generate_image(
        self,
        *,
        prompt: str,
        firebase_id_token: str,
    ) -> dict[str, str]:
        """Call POST /api/image on the real MrBunnyAI backend."""
        if not self.settings.image_enabled:
            raise FeatureDisabledError("Image generation is disabled on this MCP server.")
        clean_prompt = prompt.strip()
        if not clean_prompt or len(clean_prompt) > MAX_IMAGE_PROMPT_CHARS:
            raise ValidationError(
                f"Image prompt must be between 1 and {MAX_IMAGE_PROMPT_CHARS} characters."
            )
        data = await self._post_json(
            "/api/image",
            {"prompt": clean_prompt},
            firebase_id_token=firebase_id_token,
            timeout=self.settings.media_timeout_seconds,
            action="image generation",
        )
        image_data_url = data.get("image")
        if not isinstance(image_data_url, str) or len(image_data_url) > MAX_DATA_IMAGE_BASE64_CHARS + 64:
            raise BackendError("Image service returned invalid or oversized image data.")
        if not _DATA_IMAGE_RE.match(image_data_url):
            raise BackendError("Image service returned an unsupported image format.")
        message = str(data.get("message") or "Here's the picture!").strip()[:200]
        return {"message": message, "image_data_url": image_data_url}

    async def create_music(
        self,
        *,
        prompt: str,
        firebase_id_token: str,
    ) -> dict[str, str]:
        """Start a Treblo music generation job via POST /api/music."""
        if not self.settings.music_enabled:
            raise FeatureDisabledError("Music generation is disabled on this MCP server.")
        clean_prompt = prompt.strip()
        if not clean_prompt or len(clean_prompt) > MAX_MUSIC_PROMPT_CHARS:
            raise ValidationError(
                f"Music prompt must be between 1 and {MAX_MUSIC_PROMPT_CHARS} characters."
            )
        data = await self._post_json(
            "/api/music",
            {"action": "create", "prompt": clean_prompt},
            firebase_id_token=firebase_id_token,
            timeout=self.settings.request_timeout_seconds,
            action="music generation start",
        )
        task_id = str(data.get("taskId") or "").strip()
        if not _TASK_ID_RE.match(task_id):
            raise BackendError("Music backend did not return a valid task ID.")
        return {"task_id": task_id, "status": "PROCESSING"}

    async def get_music_status(
        self,
        *,
        task_id: str,
        firebase_id_token: str,
    ) -> dict[str, str]:
        """Poll a Treblo music generation job via POST /api/music."""
        if not self.settings.music_enabled:
            raise FeatureDisabledError("Music generation is disabled on this MCP server.")
        clean_task_id = task_id.strip()
        if not _TASK_ID_RE.match(clean_task_id):
            raise ValidationError("Invalid music task ID.")
        data = await self._post_json(
            "/api/music",
            {"action": "status", "taskId": clean_task_id},
            firebase_id_token=firebase_id_token,
            timeout=self.settings.request_timeout_seconds,
            action="music generation status check",
        )
        status = str(data.get("status") or "PROCESSING").strip()[:40]
        result: dict[str, str] = {"task_id": clean_task_id, "status": status}
        audio_url = data.get("audioUrl")
        if isinstance(audio_url, str) and audio_url.startswith("https://"):
            result["audio_url"] = audio_url
        error = data.get("error")
        if isinstance(error, str) and error.strip():
            result["error"] = error.strip()[:300]
        return result

    def capabilities(self) -> dict[str, Any]:
        """Return accurate, configuration-aware capabilities of this MCP server."""
        return {
            "service": "MrBunnyAI Official MCP Server",
            "version": "0.1.0",
            "backend_url": self.settings.mrbunny_api_base_url,
            "tools": {
                "get_mrbunny_capabilities": {
                    "available": True,
                    "auth_required": False,
                    "backend": "local",
                    "description": "Reports supported capabilities and current configuration status.",
                },
                "ask_mrbunny": {
                    "available": True,
                    "auth_required": True,
                    "backend": f"{self.settings.mrbunny_api_base_url}/api/chat",
                    "provider": "OpenRouter (openrouter/free router)",
                    "features": [
                        "MrBunnyAI system prompt & product knowledge",
                        "Optional conversation history (up to 32 messages)",
                        "Optional English Wikipedia grounding",
                        "Optional Backpack shared memory context",
                    ],
                },
                "search_wikipedia": {
                    "available": True,
                    "auth_required": False,
                    "backend": WIKIPEDIA_API_URL,
                    "provider": "English Wikipedia MediaWiki API (no API key required)",
                },
                "extract_text_from_image": {
                    "available": self.settings.ocr_enabled,
                    "auth_required": True,
                    "backend": f"{self.settings.mrbunny_api_base_url}/api/ocr",
                    "provider": "OCR.space",
                    "notes": (
                        "Enabled (uses MrBunnyAI backend /api/ocr; requires Firebase ID token)."
                        if self.settings.ocr_enabled
                        else "Disabled on this MCP server (set MRBUNNY_OCR_ENABLED=true to enable "
                        "using MrBunnyAI's Vercel OCR_API_KEY)."
                    ),
                },
                "generate_image": {
                    "available": self.settings.image_enabled,
                    "auth_required": True,
                    "backend": f"{self.settings.mrbunny_api_base_url}/api/image",
                    "provider": "OpenRouter (recraft/recraft-v4.1-flash-v2:free)",
                },
                "generate_music": {
                    "available": self.settings.music_enabled,
                    "auth_required": True,
                    "backend": f"{self.settings.mrbunny_api_base_url}/api/music",
                    "provider": "Treblo v3 (async create + status polling; frontend also has browser MusicGen fallback)",
                },
                "generate_video": {
                    "available": False,
                    "auth_required": True,
                    "backend": None,
                    "provider": "Lightricks LTX-2.3 on Hugging Face ZeroGPU",
                    "notes": (
                        "Not exposed as a server-side API route in MrBunny-AI_V3. "
                        "Video generation currently runs client-side in the browser using "
                        "each user's own Hugging Face OAuth token and ZeroGPU quota."
                    ),
                },
            },
        }
