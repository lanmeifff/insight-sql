"""FastAPI 应用入口：服务装配、路由、静态资源与统一异常处理。"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import routes_meta, routes_query
from app.config import ROOT_DIR, Settings, get_settings
from app.core.executor import SqlExecutor
from app.core.guard import SqlGuard
from app.core.pipeline import Pipeline
from app.core.semantic import SemanticLayer
from app.db import MetaStore
from app.errors import AppError, ErrorCode
from app.llm.base import LLMClient
from app.llm.factory import create_llm

logger = logging.getLogger("insightsql")

STATIC_DIR = ROOT_DIR / "app" / "static"


@dataclass(slots=True)
class AppServices:
    settings: Settings
    semantic: SemanticLayer
    llm: LLMClient
    guard: SqlGuard
    executor: SqlExecutor
    store: MetaStore
    pipeline: Pipeline


def build_services(settings: Settings) -> AppServices:
    semantic = SemanticLayer.load(settings.semantic_config_path)
    store = MetaStore(settings.meta_db_path)
    store.init_schema()
    executor = SqlExecutor(
        settings.business_db_path,
        max_rows=settings.max_rows,
        timeout_seconds=settings.query_timeout_seconds,
    )
    guard = SqlGuard(list(semantic.tables), max_rows=settings.max_rows)
    llm = create_llm(settings, semantic)
    pipeline = Pipeline(
        settings=settings,
        semantic=semantic,
        llm=llm,
        executor=executor,
        guard=guard,
        store=store,
    )
    return AppServices(
        settings=settings,
        semantic=semantic,
        llm=llm,
        guard=guard,
        executor=executor,
        store=store,
        pipeline=pipeline,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        services = build_services(resolved)
        app.state.services = services
        logger.info(
            "InsightSQL 启动：provider=%s model=%s business_db=%s",
            services.llm.provider,
            services.llm.model,
            resolved.business_db_path,
        )
        try:
            yield
        finally:
            services.store.close()

    app = FastAPI(
        title="InsightSQL",
        description="带语义层、Schema Linking、SQL 护栏、自纠错与全链路 Trace 的 Text-to-SQL Agent",
        version=resolved.app_version,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(routes_meta.router)
    app.include_router(routes_query.router)

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": int(exc.code),
                "message": exc.message,
                "data": exc.detail or {},
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        message = "请求参数不合法"
        if errors:
            location = ".".join(str(part) for part in errors[0].get("loc", []))
            message = f"请求参数不合法（{location}）：{errors[0].get('msg', '')}"
        return JSONResponse(
            status_code=422,
            content={"code": int(ErrorCode.INVALID_REQUEST), "message": message, "data": {}},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": int(ErrorCode.INVALID_REQUEST),
                "message": str(exc.detail),
                "data": {},
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("未处理异常：%s", exc)
        return JSONResponse(
            status_code=500,
            content={
                "code": int(ErrorCode.INTERNAL_ERROR),
                "message": "服务内部错误，请查看服务端日志",
                "data": {},
            },
        )

    if STATIC_DIR.exists():
        app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

    return app


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

app = create_app()