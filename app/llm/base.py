"""LLM 统一接口与 token 估算。"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


class LLMError(RuntimeError):
    """模型调用失败（网络、鉴权、返回结构异常等）。"""


@dataclass(slots=True)
class LLMResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    provider: str = ""
    cost_usd: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMClient(ABC):
    """所有 provider 实现的统一契约。"""

    provider: str = "base"
    model: str = "unknown"

    @abstractmethod
    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResult:
        """发送一轮对话，返回文本与 token 统计。"""

    @staticmethod
    def estimate_tokens(text: str) -> int:
        return max(1, math.ceil(len(text) / 3)) if text else 0

    @classmethod
    def count_message_tokens(cls, messages: list[dict[str, str]]) -> int:
        return sum(cls.estimate_tokens(message.get("content", "")) + 4 for message in messages)