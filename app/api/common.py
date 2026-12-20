"""API 通用工具：统一响应包、错误响应与 SSE 帧。"""

from __future__ import annotations

import json
from typing import Any

from fastapi.responses import JSONResponse

from app.errors import AppError


def ok(data: Any) -> dict[str, Any]:
    return {"code": 0, "message": "ok", "data": data}


def error_response(error: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={
            "code": int(error.code),
            "message": error.message,
            "data": error.detail or {},
        },
    )


def sse(event: str, data: Any) -> str:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"