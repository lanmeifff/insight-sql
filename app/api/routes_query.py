"""问答路由：同步查询与 SSE 步骤流。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.api.common import error_response, ok, sse
from app.errors import AppError, ErrorCode
from app.schemas import QueryRequest

router = APIRouter(prefix="/api", tags=["query"])


@router.post("/query")
def query(payload: QueryRequest, request: Request) -> Any:
    services = request.app.state.services
    try:
        result = services.pipeline.run(payload.question, session_id=payload.session_id)
    except AppError as exc:
        return error_response(exc)
    return ok(result.model_dump(mode="json"))


@router.post("/query/stream")
def query_stream(payload: QueryRequest, request: Request) -> StreamingResponse:
    services = request.app.state.services

    def generate() -> Iterator[str]:
        try:
            for event in services.pipeline.stream(
                payload.question, session_id=payload.session_id
            ):
                yield sse(event.kind, event.data)
        except AppError as exc:
            yield sse(
                "error",
                {
                    "code": int(exc.code),
                    "message": exc.message,
                    "run_id": (exc.detail or {}).get("run_id"),
                },
            )
        except Exception:  # SSE 断流前必须给出可读错误
            yield sse(
                "error",
                {
                    "code": int(ErrorCode.INTERNAL_ERROR),
                    "message": "服务内部错误，请查看服务端日志",
                },
            )

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )