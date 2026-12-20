"""统一错误码与异常。HTTP 状态码与业务 code 语义保持一致。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Any


class ErrorCode(IntEnum):
    """业务错误码：前三位与 HTTP 状态码对齐，便于前端和日志判断。"""

    OK = 0
    INVALID_REQUEST = 40000
    GUARD_REJECTED = 40010
    EXECUTION_FAILED = 40020
    RUN_NOT_FOUND = 40400
    QUERY_TIMEOUT = 40800
    LLM_ERROR = 50200
    LLM_OUTPUT_INVALID = 50201
    INTERNAL_ERROR = 50000


_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.GUARD_REJECTED: 400,
    ErrorCode.EXECUTION_FAILED: 400,
    ErrorCode.RUN_NOT_FOUND: 404,
    ErrorCode.QUERY_TIMEOUT: 408,
    ErrorCode.LLM_ERROR: 502,
    ErrorCode.LLM_OUTPUT_INVALID: 502,
    ErrorCode.INTERNAL_ERROR: 500,
}


@dataclass(slots=True)
class AppError(Exception):
    """可安全返回给前端的业务异常（message 不含内部堆栈 / 密钥）。"""

    code: ErrorCode
    message: str
    detail: dict[str, Any] | None = None

    @property
    def status_code(self) -> int:
        return _HTTP_STATUS.get(self.code, 500)

    def __str__(self) -> str:  # pragma: no cover - 仅用于日志
        return f"[{self.code.name}] {self.message}"