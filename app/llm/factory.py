"""LLM 工厂：按配置选择 mock 或 OpenAI 兼容实现。"""

from __future__ import annotations

from app.config import Settings
from app.core.semantic import SemanticLayer
from app.llm.base import LLMClient
from app.llm.mock import MockLLM
from app.llm.openai_compat import OpenAICompatClient


def create_llm(settings: Settings, semantic: SemanticLayer) -> LLMClient:
    if settings.llm_provider == "mock":
        return MockLLM(semantic, max_rows=settings.max_rows)
    return OpenAICompatClient(
        base_url=settings.openai_base_url,
        api_key=settings.api_key,
        model=settings.model,
        timeout_seconds=settings.llm_timeout_seconds,
        temperature=settings.temperature,
    )