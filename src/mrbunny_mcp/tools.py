"""MCP tool definitions backed by the real MrBunnyAI backend."""

from __future__ import annotations

import logging
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .auth import get_current_auth, require_firebase_token
from .client import MrBunnyClient
from .errors import AuthenticationError, MrBunnyMCPError, ValidationError

logger = logging.getLogger("mrbunny_mcp.tools")
GUEST_CHAT_LIMIT = 10
_guest_chat_counts: dict[str, int] = {}


class ChatMessageInput(BaseModel):
    """A single prior conversation message for ask_mrbunny."""

    role: Literal["user", "assistant"] = Field(
        description="Speaker role: 'user' or 'assistant'."
    )
    content: str = Field(
        min_length=1,
        max_length=8000,
        description="Text content of the message (1 to 8,000 characters).",
    )


def _handle_tool_error(tool_name: str, exc: Exception) -> None:
    if isinstance(exc, MrBunnyMCPError):
        logger.info("Tool %s failed cleanly [%s]: %s", tool_name, exc.code, exc.message)
        raise ToolError(f"[{exc.code}] {exc.message}") from exc
    logger.exception("Unexpected error in tool %s: %s", tool_name, type(exc).__name__)
    raise ToolError("[internal_error] An unexpected server error occurred.") from exc


def register_tools(mcp: MCPServer, client: MrBunnyClient) -> None:
    """Register all supported MrBunnyAI MCP tools on the given MCPServer."""

    @mcp.tool(
        name="get_mrbunny_capabilities",
        title="Get MrBunnyAI Capabilities",
        description=(
            "Return the list of MrBunnyAI capabilities exposed by this MCP server, "
            "including which tools are currently enabled, their auth requirements, "
            "and their real backing providers."
        ),
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    async def get_mrbunny_capabilities() -> dict[str, Any]:
        return client.capabilities()

    @mcp.tool(
        name="search_wikipedia",
        title="Search English Wikipedia",
        description=(
            "Search English Wikipedia using the same MediaWiki API query used by "
            "MrBunnyAI (/api/chat). Returns article titles, URLs, and introductory "
            "plain-text extracts. Requires no API key or Firebase token."
        ),
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    async def search_wikipedia(
        query: str = Field(
            min_length=1,
            max_length=300,
            description="Search query for English Wikipedia (1 to 300 characters).",
        ),
        limit: int = Field(
            default=3,
            ge=1,
            le=5,
            description="Maximum number of articles to return (1 to 5, default 3).",
        ),
    ) -> dict[str, Any]:
        try:
            results = await client.search_wikipedia(query, limit=limit)
            return {
                "query": query.strip(),
                "count": len(results),
                "results": results,
            }
        except Exception as exc:
            _handle_tool_error("search_wikipedia", exc)
            raise AssertionError("unreachable")

    @mcp.tool(
        name="ask_mrbunny",
        title="Ask MrBunnyAI",
        description=(
            "Send a question to the real MrBunnyAI chat backend (POST /api/chat on "
            "MrBunny-AI_V3) and return MrBunny's reply plus any Wikipedia sources. "
            "Requires a valid MrBunnyAI Firebase ID token."
        ),
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        ),
    )
    async def ask_mrbunny(
        question: str = Field(
            min_length=1,
            max_length=8000,
            description="The question or prompt to send to MrBunnyAI (1 to 8,000 chars).",
        ),
        history: list[ChatMessageInput] | None = Field(
            default=None,
            max_length=31,
            description="Optional prior conversation turns (up to 31 messages).",
        ),
        wikipedia_search: bool = Field(
            default=False,
            description="If true, MrBunnyAI grounds its reply with English Wikipedia articles.",
        ),
        backpack_memory: str = Field(
            default="",
            max_length=6000,
            description="Optional shared context text from a MrBunnyAI Backpack (up to 6,000 chars).",
        ),
        time_zone: str = Field(
            default="",
            max_length=80,
            description="Optional IANA time zone (e.g. 'America/Los_Angeles') for date/time awareness.",
        ),
    ) -> dict[str, Any]:
        try:
            auth_ctx = get_current_auth()
            fb_token = auth_ctx.firebase_id_token.strip()
            if not fb_token:
                used = _guest_chat_counts.get(auth_ctx.client_key, 0)
                if used >= GUEST_CHAT_LIMIT:
                    raise AuthenticationError(
                        "You've used your 10 free guest messages. "
                        "Pass X-MrBunny-Firebase-Token to continue."
                    )
                _guest_chat_counts[auth_ctx.client_key] = used + 1
            history_dicts = (
                [{"role": m.role, "content": m.content} for m in history]
                if history
                else None
            )
            return await client.ask_mrbunny(
                question=question,
                firebase_id_token=fb_token,
                history=history_dicts,
                wikipedia_search=wikipedia_search,
                backpack_memory=backpack_memory,
                time_zone=time_zone,
            )
        except Exception as exc:
            _handle_tool_error("ask_mrbunny", exc)
            raise AssertionError("unreachable")

    @mcp.tool(
        name="extract_text_from_image",
        title="Extract Text from Image (OCR)",
        description=(
            "Extract readable English text from a PNG, JPEG, WEBP, or GIF image "
            "(max 5 MB, base64 or data URL) using MrBunnyAI's /api/ocr endpoint "
            "(OCR.space). Requires a valid Firebase ID token and OCR_API_KEY configured "
            "on the MrBunnyAI backend."
        ),
        annotations=ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    async def extract_text_from_image(
        image_base64: str = Field(
            min_length=16,
            max_length=7_000_200,
            description="Base64-encoded image bytes or data:image/...;base64,... URL (max 5 MB decoded).",
        ),
    ) -> dict[str, str]:
        try:
            fb_token = require_firebase_token()
            return await client.extract_text_from_image(
                image_base64=image_base64,
                firebase_id_token=fb_token,
            )
        except Exception as exc:
            _handle_tool_error("extract_text_from_image", exc)
            raise AssertionError("unreachable")

    @mcp.tool(
        name="generate_image",
        title="Generate Image",
        description=(
            "Generate an image using MrBunnyAI's /api/image endpoint (OpenRouter "
            "recraft/recraft-v4.1-flash-v2:free). Returns a status message and a "
            "base64 data URL. Requires a valid Firebase ID token."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        ),
    )
    async def generate_image(
        prompt: str = Field(
            min_length=1,
            max_length=1200,
            description="Description of the image to generate (1 to 1,200 characters).",
        ),
    ) -> dict[str, str]:
        try:
            fb_token = require_firebase_token()
            return await client.generate_image(
                prompt=prompt,
                firebase_id_token=fb_token,
            )
        except Exception as exc:
            _handle_tool_error("generate_image", exc)
            raise AssertionError("unreachable")

    @mcp.tool(
        name="generate_music",
        title="Generate Music",
        description=(
            "Start or check a music generation task using MrBunnyAI's /api/music "
            "endpoint (Treblo v3). Call with action='create' and a prompt to receive "
            "a task_id, then poll with action='status' and that task_id until status "
            "is 'SUCCESS' (returning audio_url) or 'FAILURE'. Requires a valid Firebase ID token."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        ),
    )
    async def generate_music(
        action: Literal["create", "status"] = Field(
            default="create",
            description="'create' to start a new track or 'status' to check an existing task_id.",
        ),
        prompt: str = Field(
            default="",
            max_length=1000,
            description="Music description (required when action='create', 1 to 1,000 chars).",
        ),
        task_id: str = Field(
            default="",
            max_length=160,
            description="Task ID returned by action='create' (required when action='status').",
        ),
    ) -> dict[str, str]:
        try:
            fb_token = require_firebase_token()
            if action == "create":
                if not prompt.strip():
                    raise ValidationError("prompt is required when action='create'.")
                return await client.create_music(prompt=prompt, firebase_id_token=fb_token)
            if not task_id.strip():
                raise ValidationError("task_id is required when action='status'.")
            return await client.get_music_status(task_id=task_id, firebase_id_token=fb_token)
        except Exception as exc:
            _handle_tool_error("generate_music", exc)
            raise AssertionError("unreachable")
