"""OpenAI 兼容客户端：适配 OpenAI / DeepSeek / Moonshot / Ollama 等。"""

from __future__ import annotations

from typing import Any

import httpx

from app.llm.base import LLMClient, LLMError, LLMResult
from app.llm.pricing import estimate_cost

_JSON_FORMAT = {"type": "json_object"}


class OpenAICompatClient(LLMClient):
    provider = "openai"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 30.0,
        temperature: float = 0.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.temperature = temperature

    @property
    def _endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResult:
        if not self.api_key:
            raise LLMError(
                "provider=openai 但未配置 INSIGHTSQL_OPENAI_API_KEY，请检查 .env 后重启服务"
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if response_format is not None:
            payload["response_format"] = response_format

        response = self._post(payload)
        if response is None and response_format is not None:
            # 部分兼容服务不支持 response_format，降级为普通调用。
            payload.pop("response_format", None)
            response = self._post(payload)
        if response is None:  # pragma: no cover - _post 内部已抛出
            raise LLMError("模型服务未返回有效响应")

        try:
            content = response["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("模型返回结构异常：缺少 choices[0].message.content") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("模型返回了空内容")

        usage = response.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or self.count_message_tokens(messages))
        completion_tokens = int(
            usage.get("completion_tokens") or self.estimate_tokens(content)
        )
        model = str(response.get("model") or self.model)
        return LLMResult(
            text=content.strip(),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
            provider=self.provider,
            cost_usd=estimate_cost(model, prompt_tokens, completion_tokens),
        )

    def _post(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                response = client.post(self._endpoint, json=payload, headers=headers)
                if response.status_code in {400, 404, 422} and "response_format" in payload:
                    return None
                response.raise_for_status()
                data = response.json()
        except httpx.TimeoutException as exc:
            raise LLMError(f"模型请求超时（>{self.timeout_seconds:g}s）") from exc
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:200].replace(self.api_key, "***")
            raise LLMError(f"模型服务返回 HTTP {exc.response.status_code}：{detail}") from exc
        except (httpx.RequestError, ValueError) as exc:
            raise LLMError(f"无法连接模型服务：{exc}") from exc
        if not isinstance(data, dict):
            raise LLMError("模型服务返回了非 JSON 对象")
        return data