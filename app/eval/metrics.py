"""评测指标：结果集多重集比较与汇总统计。"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

_FLOAT_DIGITS = 6


@dataclass(slots=True)
class CaseOutcome:
    id: str
    question: str
    tags: list[str] = field(default_factory=list)
    valid_sql: bool = False
    execution_match: bool = False
    latency_ms: int = 0
    tokens: int = 0
    error: str | None = None
    generated_sql: str | None = None
    linked_tokens: int = 0
    full_tokens: int = 0


def normalize_rows(rows: list[list[Any]]) -> list[tuple[Any, ...]]:
    """把行规范化为可哈希元组：浮点四舍五入，消除精度噪声。"""

    normalized: list[tuple[Any, ...]] = []
    for row in rows:
        values: list[Any] = []
        for value in row:
            if isinstance(value, bool):
                values.append(int(value))
            elif isinstance(value, float):
                values.append(round(value, _FLOAT_DIGITS))
            else:
                values.append(value)
        normalized.append(tuple(values))
    return normalized


def results_match(expected_rows: list[list[Any]], actual_rows: list[list[Any]]) -> bool:
    """按行多重集比较（忽略行顺序），列数必须一致。"""

    if len(expected_rows) != len(actual_rows):
        return False
    if not expected_rows:
        return True
    expected = normalize_rows(expected_rows)
    actual = normalize_rows(actual_rows)
    if any(len(row) != len(expected[0]) for row in expected):
        return False
    if any(len(row) != len(actual[0]) for row in actual):
        return False
    return Counter(expected) == Counter(actual)


@dataclass(slots=True)
class EvalSummary:
    total: int
    valid_sql_rate: float
    execution_accuracy: float
    avg_latency_ms: float
    avg_tokens: float
    linked_tokens: int
    full_tokens: int
    schema_linking_saved_percent: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "valid_sql_rate": round(self.valid_sql_rate, 4),
            "execution_accuracy": round(self.execution_accuracy, 4),
            "avg_latency_ms": round(self.avg_latency_ms, 2),
            "avg_tokens": round(self.avg_tokens, 1),
            "schema_linking": {
                "linked_tokens": self.linked_tokens,
                "full_tokens": self.full_tokens,
                "saved_percent": round(self.schema_linking_saved_percent, 2),
            },
        }


def summarize(outcomes: list[CaseOutcome]) -> EvalSummary:
    total = len(outcomes)
    if total == 0:
        return EvalSummary(0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0.0)
    valid = sum(1 for item in outcomes if item.valid_sql)
    matches = sum(1 for item in outcomes if item.valid_sql and item.execution_match)
    latency = sum(item.latency_ms for item in outcomes) / total
    tokens = sum(item.tokens for item in outcomes) / total
    linked = sum(item.linked_tokens for item in outcomes if item.valid_sql)
    full = sum(item.full_tokens for item in outcomes if item.valid_sql)
    saved = (full - linked) / full * 100 if full else 0.0
    return EvalSummary(
        total=total,
        valid_sql_rate=valid / total,
        execution_accuracy=matches / total,
        avg_latency_ms=latency,
        avg_tokens=tokens,
        linked_tokens=linked,
        full_tokens=full,
        schema_linking_saved_percent=saved,
    )


def outcomes_to_json(outcomes: list[CaseOutcome]) -> list[dict[str, Any]]:
    return [
        {
            "id": item.id,
            "question": item.question,
            "tags": item.tags,
            "valid_sql": item.valid_sql,
            "execution_accuracy": item.execution_match,
            "latency_ms": item.latency_ms,
            "tokens": item.tokens,
            "error": item.error,
            "generated_sql": item.generated_sql,
        }
        for item in outcomes
    ]


def dumps_report(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)