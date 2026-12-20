"""元信息路由：health / catalog / examples / runs。"""

from __future__ import annotations

import json
from datetime import UTC
from typing import Any

from fastapi import APIRouter, Query, Request

from app.api.common import ok
from app.config import Settings
from app.db import MetaStore
from app.errors import AppError, ErrorCode
from app.schemas import (
    CatalogOut,
    ColumnInfo,
    HealthInfo,
    RunDetail,
    RunSummary,
    SchemaLinkInfo,
    StepInfo,
)

router = APIRouter(prefix="/api", tags=["meta"])


def _settings(request: Request) -> Settings:
    return request.app.state.services.settings


def _store(request: Request) -> MetaStore:
    return request.app.state.services.store


def _summary(run: Any) -> RunSummary:
    return RunSummary(
        id=run.id,
        question=run.question,
        status=run.status,
        title=run.title,
        provider=run.provider,
        model=run.model,
        total_tokens=run.total_tokens,
        latency_ms=run.latency_ms,
        created_at=run.created_at.replace(tzinfo=UTC),
    )


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    settings = _settings(request)
    services = request.app.state.services
    business_ready = settings.business_db_path.exists()
    info = HealthInfo(
        status="ok" if business_ready else "degraded",
        version=settings.app_version,
        provider=services.llm.provider,
        model=services.llm.model,
        business_db_ready=business_ready,
        runs_recorded=services.store.count_runs(),
    )
    return ok(info.model_dump())


@router.get("/catalog")
def catalog(request: Request) -> dict[str, Any]:
    services = request.app.state.services
    examples = services.store.list_examples() or services.semantic.examples
    payload: CatalogOut = services.semantic.catalog(examples=examples)
    return ok(payload.model_dump())


@router.get("/examples")
def examples(request: Request) -> dict[str, Any]:
    services = request.app.state.services
    items = services.store.list_examples() or services.semantic.examples
    return ok({"examples": items})


@router.get("/runs")
def list_runs(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    runs = _store(request).list_runs(limit=limit)
    return ok({"runs": [_summary(run).model_dump(mode="json") for run in runs]})


@router.get("/runs/{run_id}")
def get_run(request: Request, run_id: int) -> dict[str, Any]:
    run = _store(request).get_run(run_id)
    if run is None:
        raise AppError(ErrorCode.RUN_NOT_FOUND, f"运行记录不存在：{run_id}")

    result_payload: dict[str, Any] = {}
    if run.result_json:
        try:
            result_payload = json.loads(run.result_json)
        except json.JSONDecodeError:
            result_payload = {}
    chart_payload = None
    if run.chart_json:
        try:
            chart_payload = json.loads(run.chart_json)
        except json.JSONDecodeError:
            chart_payload = None
    schema_payload = None
    if run.schema_link_json:
        try:
            schema_payload = SchemaLinkInfo.model_validate(json.loads(run.schema_link_json))
        except (json.JSONDecodeError, ValueError):
            schema_payload = None

    steps: list[StepInfo] = []
    for step in run.steps:
        detail = None
        if step.detail_json:
            try:
                detail = json.loads(step.detail_json)
            except json.JSONDecodeError:
                detail = None
        steps.append(
            StepInfo(
                seq=step.seq,
                name=step.name,
                label=step.label,
                status=step.status,
                detail=detail,
                error=step.error,
                duration_ms=step.duration_ms,
            )
        )

    detail = RunDetail(
        run=_summary(run),
        sql=run.sql,
        summary=run.summary,
        error_code=run.error_code,
        error_message=run.error_message,
        attempts=run.attempts,
        schema_link=schema_payload,
        chart=chart_payload,
        columns=[ColumnInfo(**column) for column in result_payload.get("columns", [])],
        rows=result_payload.get("rows", []),
        steps=steps,
    )
    return ok(detail.model_dump(mode="json"))