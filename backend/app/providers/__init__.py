from __future__ import annotations

from ..config import config
from .base import ChatChunk, Provider, ToolCall
from .lmstudio import LMStudioProvider
from .ollama import OllamaProvider

ollama = OllamaProvider(
    config.ollama.base_url,
    num_ctx=int(config.llm.get("num_ctx", 8192)),
    num_predict=int(config.llm.get("max_output_tokens", 2048)),
)
lmstudio = LMStudioProvider(
    config.lmstudio.base_url,
    max_tokens=int(config.llm.get("max_output_tokens", 2048)),
)

PROVIDERS: dict[str, Provider] = {"ollama": ollama, "lmstudio": lmstudio}


def get_provider(name: str | None = None) -> Provider:
    key = (name or config.llm.provider).lower()
    if key not in PROVIDERS:
        raise ValueError(f"Unknown provider '{key}'. Use one of: {', '.join(PROVIDERS)}")
    return PROVIDERS[key]


__all__ = ["ChatChunk", "Provider", "ToolCall", "PROVIDERS", "get_provider", "ollama", "lmstudio"]
