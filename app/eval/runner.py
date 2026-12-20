"""评测执行器：对 golden set 逐题运行 pipeline，与 expected_sql 的结果集对比。"""

from __future__ import annotations

import json
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.core.executor import ExecutionError, SqlExecutor
from app.core.guard import SqlGuard
from app.core.pipeline import Pipeline
from app.core.semantic import SemanticLayer
from app.db import MetaStore
from app.errors import AppError
from app.eval.metrics import CaseOutcome, EvalSummary, outcomes_to_json, results_match, summarize
from app.llm.factory import create_llm


class GoldenDatasetError(RuntimeError):
    """golden 数据集格式错误。"""


@dataclass(slots=True)
class GoldenCase:
    id: str
    question: str
    expected_sql: str
    tags: list[str] = field(default_factory=list)


@dataclass(slots=True)
class EvalReport:
    dataset: str
    provider: str
    model: str
    summary: EvalSummary
    outcomes: list[CaseOutcome]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "provider": self.provider,
            "model": self.model,
            **self.summary.to_dict(),
            "results": outcomes_to_json(self.outcomes),
        }


def load_golden(path: Path) -> list[GoldenCase]:
    if not path.exists():
        raise GoldenDatasetError(f"评测集不存在：{path}")
    cases: list[GoldenCase] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise GoldenDatasetError(f"第 {line_number} 行不是合法 JSON：{exc.msg}") from exc
        if not isinstance(payload, dict):
            raise GoldenDatasetError(f"第 {line_number} 行必须是 JSON 对象")
        missing = {"id", "question", "expected_sql"} - payload.keys()
        if missing:
            raise GoldenDatasetError(f"第 {line_number} 行缺少字段：{', '.join(sorted(missing))}")
        cases.append(
            GoldenCase(
                id=str(payload["id"]),
                question=str(payload["question"]),
                expected_sql=str(payload["expected_sql"]),
                tags=[str(tag) for tag in payload.get("tags", [])],
            )
        )
    if not cases:
        raise GoldenDatasetError("评测集为空")
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise GoldenDatasetError("评测集存在重复的 id")
    return cases


def run_eval(
    dataset: Path,
    *,
    provider: str | None = None,
    model: str | None = None,
    limit: int | None = None,
    settings: Settings | None = None,
) -> EvalReport:
    """执行评测。元数据库使用临时目录，不污染真实运行记录。"""

    base = settings or get_settings()
    updates: dict[str, Any] = {}
    if provider:
        updates["llm_provider"] = provider
    if model:
        updates["model"] = model
    cases = load_golden(dataset)
    if limit is not None:
        cases = cases[: max(0, limit)]

    with tempfile.TemporaryDirectory(prefix="insightsql-eval-") as temp_dir:
        eval_settings = base.model_copy(
            update={**updates, "meta_db_path": Path(temp_dir) / "meta.db"}
        )
        semantic = SemanticLayer.load(eval_settings.semantic_config_path)
        store = MetaStore(eval_settings.meta_db_path)
        store.init_schema()
        executor = SqlExecutor(
            eval_settings.business_db_path,
            max_rows=eval_settings.max_rows,
            timeout_seconds=eval_settings.query_timeout_seconds,
        )
        llm = create_llm(eval_settings, semantic)
        pipeline = Pipeline(
            settings=eval_settings,
            semantic=semantic,
            llm=llm,
            executor=executor,
            guard=SqlGuard(list(semantic.tables), max_rows=eval_settings.max_rows),
            store=store,
        )
        outcomes: list[CaseOutcome] = []
        try:
            for case in cases:
                outcomes.append(_evaluate_case(case, pipeline, executor, store))
        finally:
            store.close()

    return EvalReport(
        dataset=str(dataset),
        provider=llm.provider,
        model=llm.model,
        summary=summarize(outcomes),
        outcomes=outcomes,
    )


def _evaluate_case(
    case: GoldenCase,
    pipeline: Pipeline,
    executor: SqlExecutor,
    store: MetaStore,
) -> CaseOutcome:
    started = time.perf_counter()
    outcome = CaseOutcome(id=case.id, question=case.question, tags=case.tags)
    try:
        result = pipeline.run(case.question)
    except AppError as exc:
        outcome.latency_ms = int((time.perf_counter() - started) * 1000)
        outcome.error = exc.message
        run_id = (exc.detail or {}).get("run_id")
        if isinstance(run_id, int):
            run = store.get_run(run_id)
            outcome.generated_sql = run.sql if run else None
        return outcome
    except Exception as exc:  # pragma: no cover - 评测兜底
        outcome.latency_ms = int((time.perf_counter() - started) * 1000)
        outcome.error = f"{type(exc).__name__}: {exc}"
        return outcome

    outcome.latency_ms = int((time.perf_counter() - started) * 1000)
    outcome.valid_sql = True
    outcome.generated_sql = result.sql
    outcome.tokens = result.tokens.total
    outcome.linked_tokens = result.schema_link.linked_tokens
    outcome.full_tokens = result.schema_link.full_tokens

    try:
        expected = executor.execute(case.expected_sql)
    except ExecutionError as exc:
        outcome.error = f"expected_sql 执行失败：{exc.message}"
        return outcome
    outcome.execution_match = results_match(expected.rows, result.rows)
    return outcome