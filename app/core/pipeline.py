"""核心编排：语义检索 → Schema Linking → 生成 → 护栏 → 执行 → 自纠错 → 总结 → Trace。"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from app.config import Settings
from app.core.chart import infer_chart
from app.core.executor import ExecutionError, ExecutionResult, SqlExecutor
from app.core.guard import SqlGuard
from app.core.prompts import build_retry_messages, build_sql_messages, build_summary_messages
from app.core.schema_link import SchemaLinker, SchemaLinkResult
from app.core.semantic import SemanticLayer
from app.db import MetaStore
from app.errors import AppError, ErrorCode
from app.llm.base import LLMClient, LLMError
from app.schemas import (
    ColumnInfo,
    QueryResult,
    SchemaLinkInfo,
    TokenUsage,
)


class LLMOutputError(RuntimeError):
    """模型输出无法解析为约定的 JSON。"""


@dataclass(slots=True)
class SqlPayload:
    sql: str
    title: str
    explanation: str
    chart: dict[str, Any] | None = None


@dataclass(slots=True)
class PipelineEvent:
    kind: Literal["step", "result", "error"]
    data: dict[str, Any]


def parse_sql_payload(text: str) -> SqlPayload:
    """解析模型输出的严格 JSON；兼容偶发的 Markdown 围栏。"""

    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = candidate.strip("`")
        if candidate.lower().startswith("json"):
            candidate = candidate[4:]
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        if start < 0:
            raise LLMOutputError("模型输出不是合法 JSON：未找到 JSON 对象") from None
        try:
            data, _ = json.JSONDecoder().raw_decode(candidate[start:])
        except json.JSONDecodeError as exc:
            raise LLMOutputError(f"模型输出 JSON 解析失败：{exc.msg}") from exc

    if not isinstance(data, dict):
        raise LLMOutputError("模型输出必须是 JSON 对象")
    sql = data.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        raise LLMOutputError("模型输出缺少非空 sql 字段")
    chart = data.get("chart")
    if chart is not None and not isinstance(chart, dict):
        chart = None
    return SqlPayload(
        sql=sql.strip(),
        title=str(data.get("title") or "查询结果")[:60],
        explanation=str(data.get("explanation") or "")[:500],
        chart=chart,
    )


class Pipeline:
    """一次问答的执行器。线程安全：每次调用独立 run，依赖本身无共享可变状态。"""

    def __init__(
        self,
        *,
        settings: Settings,
        semantic: SemanticLayer,
        llm: LLMClient,
        executor: SqlExecutor,
        guard: SqlGuard,
        store: MetaStore,
    ) -> None:
        self.settings = settings
        self.semantic = semantic
        self.llm = llm
        self.executor = executor
        self.guard = guard
        self.store = store
        self.linker = SchemaLinker(semantic)

    # --------------------------------------------------------------- public
    def run(self, question: str, session_id: str | None = None) -> QueryResult:
        result: QueryResult | None = None
        error: PipelineEvent | None = None
        for event in self.stream(question, session_id=session_id):
            if event.kind == "result":
                result = QueryResult.model_validate(event.data)
            elif event.kind == "error":
                error = event
        if result is not None:
            return result
        if error is not None:
            data = error.data
            raise AppError(
                code=ErrorCode(int(data["code"])),
                message=str(data["message"]),
                detail={"run_id": data.get("run_id"), "attempts": data.get("attempts")},
            )
        raise AppError(ErrorCode.INTERNAL_ERROR, "问答执行未产生结果")  # pragma: no cover

    def stream(self, question: str, session_id: str | None = None) -> Iterator[PipelineEvent]:
        run_id = self.store.create_run(
            question,
            session_id=session_id,
            provider=self.llm.provider,
            model=self.llm.model,
        )
        try:
            yield from self._stream_run(run_id, question)
        except Exception as exc:  # 兜底：任何未预期异常都不应该让 SSE 断流
            message = f"服务内部错误：{type(exc).__name__}"
            self.store.finish_run(
                run_id,
                status="error",
                error_code=int(ErrorCode.INTERNAL_ERROR),
                error_message=message,
            )
            yield PipelineEvent(
                kind="error",
                data={
                    "code": int(ErrorCode.INTERNAL_ERROR),
                    "message": message,
                    "run_id": run_id,
                    "attempts": 0,
                },
            )

    # ------------------------------------------------------------- internals
    def _stream_run(self, run_id: int, question: str) -> Iterator[PipelineEvent]:
        started = time.monotonic()
        seq = 0

        def step(
            name: str,
            label: str,
            status: str,
            *,
            detail: dict[str, Any] | None = None,
            error: str | None = None,
            duration_ms: int = 0,
        ) -> PipelineEvent:
            nonlocal seq
            seq += 1
            self.store.add_step(
                run_id,
                seq=seq,
                name=name,
                label=label,
                status=status,
                detail=detail,
                error=error,
                duration_ms=duration_ms,
            )
            return PipelineEvent(
                kind="step",
                data={
                    "name": name,
                    "label": label,
                    "status": status,
                    "detail": detail,
                    "error": error,
                    "duration_ms": duration_ms,
                },
            )

        # 1. 意图识别与语义检索
        link_started = time.monotonic()
        link = self.linker.link(question)
        yield step(
            "semantic_search",
            "语义检索",
            "ok",
            detail={
                "metrics": link.metrics[:6],
                "dimensions": link.dimensions[:8],
                "matched_terms": link.matched_terms,
            },
            duration_ms=int((time.monotonic() - link_started) * 1000),
        )
        yield step(
            "schema_link",
            "Schema Linking",
            "ok",
            detail={
                "tables": link.tables,
                "metrics": link.metrics,
                "linked_tokens": link.linked_tokens,
                "full_tokens": link.full_tokens,
                "saved_percent": link.saved_percent,
            },
            duration_ms=0,
        )

        messages = build_sql_messages(question, link)
        prompt_tokens = 0
        completion_tokens = 0
        cost_usd = 0.0
        max_attempts = self.settings.max_retries + 1
        last_sql: str | None = None
        last_error = ""
        last_code = ErrorCode.INTERNAL_ERROR

        for attempt in range(1, max_attempts + 1):
            gen_started = time.monotonic()
            try:
                llm_result = self.llm.chat(
                    messages,
                    response_format={"type": "json_object"},
                )
                payload = parse_sql_payload(llm_result.text)
            except (LLMError, LLMOutputError) as exc:
                message = getattr(exc, "message", None) or str(exc)
                last_error = f"生成失败：{message}"
                last_code = (
                    ErrorCode.LLM_OUTPUT_INVALID
                    if isinstance(exc, LLMOutputError)
                    else ErrorCode.LLM_ERROR
                )
                yield step(
                    "generate_sql",
                    f"生成 SQL（第 {attempt} 次）",
                    "error",
                    detail={"attempt": attempt, "model": self.llm.model},
                    error=message,
                    duration_ms=int((time.monotonic() - gen_started) * 1000),
                )
                if attempt < max_attempts:
                    messages = build_retry_messages(
                        messages, last_sql=last_sql or "<无>", error=message
                    )
                    continue
                break

            prompt_tokens += llm_result.prompt_tokens
            completion_tokens += llm_result.completion_tokens
            cost_usd += llm_result.cost_usd
            last_sql = payload.sql
            yield step(
                "generate_sql",
                f"生成 SQL（第 {attempt} 次）",
                "ok",
                detail={
                    "attempt": attempt,
                    "model": llm_result.model,
                    "title": payload.title,
                    "prompt_tokens": llm_result.prompt_tokens,
                    "completion_tokens": llm_result.completion_tokens,
                },
                duration_ms=int((time.monotonic() - gen_started) * 1000),
            )

            guard_result = self.guard.validate(payload.sql)
            if not guard_result.ok:
                reason = guard_result.reason or "SQL 未通过安全校验"
                last_error = reason
                last_code = ErrorCode.GUARD_REJECTED
                yield step(
                    "guard",
                    f"SQL 安全校验（第 {attempt} 次）",
                    "error",
                    detail={"attempt": attempt, "sql": payload.sql},
                    error=reason,
                    duration_ms=0,
                )
                if attempt < max_attempts:
                    messages = build_retry_messages(
                        messages, last_sql=payload.sql, error=reason
                    )
                    continue
                break

            assert guard_result.sql is not None
            yield step(
                "guard",
                f"SQL 安全校验（第 {attempt} 次）",
                "ok",
                detail={
                    "attempt": attempt,
                    "limit_applied": guard_result.limit_applied,
                    "was_wrapped": guard_result.was_wrapped,
                },
                duration_ms=0,
            )

            exec_started = time.monotonic()
            try:
                execution = self.executor.execute(guard_result.sql)
            except ExecutionError as exc:
                last_error = f"执行失败：{exc.message}"
                last_code = exc.code
                yield step(
                    "execute",
                    f"只读执行（第 {attempt} 次）",
                    "error",
                    detail={"attempt": attempt},
                    error=exc.message,
                    duration_ms=int((time.monotonic() - exec_started) * 1000),
                )
                if attempt < max_attempts:
                    messages = build_retry_messages(
                        messages, last_sql=payload.sql, error=exc.message
                    )
                    continue
                break

            yield step(
                "execute",
                f"只读执行（第 {attempt} 次）",
                "ok",
                detail={
                    "attempt": attempt,
                    "row_count": execution.row_count,
                    "truncated": execution.truncated,
                    "elapsed_ms": execution.elapsed_ms,
                },
                duration_ms=int((time.monotonic() - exec_started) * 1000),
            )

            summary_started = time.monotonic()
            summary, summary_tokens = self._summarize(question, payload.sql, execution, link)
            prompt_tokens += summary_tokens[0]
            completion_tokens += summary_tokens[1]
            cost_usd += summary_tokens[2]
            yield step(
                "summarize",
                "生成摘要",
                "ok",
                detail={"chars": len(summary), "model": self.llm.model},
                duration_ms=int((time.monotonic() - summary_started) * 1000),
            )

            columns = [ColumnInfo(**column) for column in execution.columns]
            chart = infer_chart(question, execution.columns, execution.rows, payload.chart)
            schema_link = self._schema_link_info(link)
            latency_ms = int((time.monotonic() - started) * 1000)
            result = QueryResult(
                run_id=run_id,
                question=question,
                title=payload.title,
                sql=guard_result.sql,
                explanation=payload.explanation,
                summary=summary,
                columns=columns,
                rows=execution.rows,
                row_count=execution.row_count,
                truncated=execution.truncated,
                chart=chart,
                schema_link=schema_link,
                provider=self.llm.provider,
                model=self.llm.model,
                tokens=TokenUsage(
                    prompt=prompt_tokens,
                    completion=completion_tokens,
                    total=prompt_tokens + completion_tokens,
                    cost_usd=round(cost_usd, 6),
                ),
                latency_ms=latency_ms,
                attempts=attempt,
                schema_link_token_saving=link.saved_percent,
            )
            self.store.finish_run(
                run_id,
                status="success",
                title=result.title,
                sql=result.sql,
                summary=result.summary,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                cost_usd=round(cost_usd, 6),
                latency_ms=latency_ms,
                attempts=attempt,
                result={
                    "columns": [column.model_dump() for column in columns],
                    "rows": execution.rows,
                    "row_count": execution.row_count,
                    "truncated": execution.truncated,
                },
                chart=chart.model_dump() if chart else None,
                schema_link=schema_link.model_dump(),
            )
            yield PipelineEvent(kind="result", data=result.model_dump())

            # 自我纠错：成功则结束
            return

        # 所有尝试均失败
        latency_ms = int((time.monotonic() - started) * 1000)
        message = last_error or "查询失败"
        self.store.finish_run(
            run_id,
            status="error",
            sql=last_sql,
            error_code=int(last_code),
            error_message=message,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            cost_usd=round(cost_usd, 6),
            latency_ms=latency_ms,
            attempts=max_attempts,
            schema_link=self._schema_link_info(link).model_dump(),
        )
        yield PipelineEvent(
            kind="error",
            data={
                "code": int(last_code),
                "message": message,
                "run_id": run_id,
                "attempts": max_attempts,
            },
        )

    # --------------------------------------------------------------- helpers
    def _summarize(
        self,
        question: str,
        sql: str,
        execution: ExecutionResult,
        link: SchemaLinkResult,
    ) -> tuple[str, tuple[int, int, float]]:
        label, unit, number_format = self._metric_meta(link, execution)
        messages = build_summary_messages(
            question,
            sql,
            execution.columns,
            execution.rows,
            metric_label=label,
            unit=unit,
            metric_format=number_format,
            row_count=execution.row_count,
        )
        try:
            llm_result = self.llm.chat(messages)
        except LLMError:
            return self._fallback_summary(execution), (0, 0, 0.0)
        text = llm_result.text.strip()
        if not text:
            return self._fallback_summary(execution), (
                llm_result.prompt_tokens,
                llm_result.completion_tokens,
                llm_result.cost_usd,
            )
        return text, (
            llm_result.prompt_tokens,
            llm_result.completion_tokens,
            llm_result.cost_usd,
        )

    def _metric_meta(
        self,
        link: SchemaLinkResult,
        execution: ExecutionResult,
    ) -> tuple[str, str, str]:
        column_names = {column["name"] for column in execution.columns}
        for name in link.metrics:
            if name in self.semantic.metrics and name in column_names:
                metric = self.semantic.metric(name)
                return metric.label, metric.unit, metric.format
        return "", "", "number"

    @staticmethod
    def _schema_link_info(link: SchemaLinkResult) -> SchemaLinkInfo:
        return SchemaLinkInfo(
            tables=link.tables,
            metrics=link.metrics,
            dimensions=link.dimensions,
            matched_terms=link.matched_terms,
            linked_tokens=link.linked_tokens,
            full_tokens=link.full_tokens,
            saved_percent=link.saved_percent,
        )

    @staticmethod
    def _fallback_summary(execution: ExecutionResult) -> str:
        if not execution.rows:
            return "没有查询到符合条件的数据。"
        return f"查询返回 {execution.row_count} 行结果。"