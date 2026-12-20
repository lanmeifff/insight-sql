"""Pipeline 测试：成功链路、护栏拒绝、执行失败自纠错与 trace 落库。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.config import Settings
from app.core.executor import SqlExecutor
from app.core.guard import SqlGuard
from app.core.pipeline import Pipeline
from app.core.semantic import SemanticLayer
from app.db import MetaStore
from app.errors import AppError, ErrorCode
from app.llm.base import LLMClient, LLMResult

VALID_SQL = json.dumps(
    {
        "sql": "SELECT COUNT(*) AS user_count FROM users",
        "title": "用户总数",
        "chart": None,
        "explanation": "统计用户表行数。",
    },
    ensure_ascii=False,
)
INVALID_COLUMN_SQL = json.dumps(
    {
        "sql": "SELECT missing_column FROM users",
        "title": "错误列名",
        "chart": None,
        "explanation": "用于测试自纠错。",
    },
    ensure_ascii=False,
)
DANGEROUS_SQL = json.dumps(
    {
        "sql": "DROP TABLE users",
        "title": "危险 SQL",
        "chart": None,
        "explanation": "用于测试护栏。",
    },
    ensure_ascii=False,
)


class ScriptedLLM(LLMClient):
    """按顺序返回预设 SQL 的假模型；摘要请求返回固定文本。"""

    provider = "fake"
    model = "fake-model"

    def __init__(self, responses: list[str]) -> None:
        self.responses = responses
        self.calls = 0

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResult:
        del response_format
        if any("RESULT_JSON:" in message.get("content", "") for message in messages):
            return LLMResult(
                text="共返回 1 行数据，用户总数为 40。",
                prompt_tokens=4,
                completion_tokens=8,
                model=self.model,
                provider=self.provider,
            )
        index = min(self.calls, len(self.responses) - 1)
        self.calls += 1
        return LLMResult(
            text=self.responses[index],
            prompt_tokens=10,
            completion_tokens=20,
            model=self.model,
            provider=self.provider,
        )


def _pipeline(
    settings: Settings,
    semantic: SemanticLayer,
    store: MetaStore,
    executor: SqlExecutor,
    guard: SqlGuard,
    responses: list[str],
) -> Pipeline:
    return Pipeline(
        settings=settings,
        semantic=semantic,
        llm=ScriptedLLM(responses),
        executor=executor,
        guard=guard,
        store=store,
    )


def test_pipeline_success_records_trace(
    pipeline: Pipeline, store: MetaStore
) -> None:
    result = pipeline.run("2025 年各城市的客单价")
    assert result.sql.startswith("SELECT")
    assert result.row_count > 0
    assert result.summary
    assert result.schema_link_token_saving > 0
    assert result.chart is not None

    run = store.get_run(result.run_id)
    assert run is not None
    assert run.status == "success"
    step_names = [step.name for step in run.steps]
    assert step_names[:2] == ["semantic_search", "schema_link"]
    assert "generate_sql" in step_names
    assert "guard" in step_names
    assert "execute" in step_names
    assert "summarize" in step_names
    assert run.total_tokens > 0


def test_pipeline_self_corrects_execution_error(
    settings: Settings,
    semantic: SemanticLayer,
    store: MetaStore,
    executor: SqlExecutor,
    guard: SqlGuard,
) -> None:
    engine = _pipeline(
        settings, semantic, store, executor, guard, [INVALID_COLUMN_SQL, VALID_SQL]
    )
    result = engine.run("用户总数是多少")
    assert result.attempts == 2
    assert "users" in result.sql
    run = store.get_run(result.run_id)
    assert run is not None
    failed_steps = [step for step in run.steps if step.status == "error"]
    assert failed_steps
    assert failed_steps[0].name == "execute"


def test_pipeline_self_corrects_guard_rejection(
    settings: Settings,
    semantic: SemanticLayer,
    store: MetaStore,
    executor: SqlExecutor,
    guard: SqlGuard,
) -> None:
    engine = _pipeline(settings, semantic, store, executor, guard, [DANGEROUS_SQL, VALID_SQL])
    result = engine.run("删除用户表")
    assert result.attempts == 2
    run = store.get_run(result.run_id)
    assert run is not None
    guard_steps = [step for step in run.steps if step.name == "guard"]
    assert guard_steps[0].status == "error"


def test_pipeline_rejects_when_all_attempts_fail(
    settings: Settings,
    semantic: SemanticLayer,
    store: MetaStore,
    executor: SqlExecutor,
    guard: SqlGuard,
) -> None:
    engine = _pipeline(settings, semantic, store, executor, guard, [DANGEROUS_SQL])
    with pytest.raises(AppError) as excinfo:
        engine.run("DROP TABLE users")
    assert excinfo.value.code == ErrorCode.GUARD_REJECTED
    assert "SELECT" in excinfo.value.message

    runs = store.list_runs()
    assert runs[0].status == "error"
    assert runs[0].attempts == settings.max_retries + 1


def test_pipeline_returns_error_event_over_stream(
    settings: Settings,
    semantic: SemanticLayer,
    store: MetaStore,
    executor: SqlExecutor,
    guard: SqlGuard,
) -> None:
    engine = _pipeline(settings, semantic, store, executor, guard, [DANGEROUS_SQL])
    events = list(engine.stream("DROP TABLE users"))
    assert events[-1].kind == "error"
    assert events[-1].data["code"] == int(ErrorCode.GUARD_REJECTED)
    step_events = [event for event in events if event.kind == "step"]
    assert any(event.data["status"] == "error" for event in step_events)


def test_pipeline_falls_back_when_llm_output_invalid(
    settings: Settings,
    semantic: SemanticLayer,
    store: MetaStore,
    executor: SqlExecutor,
    guard: SqlGuard,
) -> None:
    engine = _pipeline(settings, semantic, store, executor, guard, ["not-json", VALID_SQL])
    result = engine.run("用户数")
    assert result.attempts == 2
    assert "users" in result.sql