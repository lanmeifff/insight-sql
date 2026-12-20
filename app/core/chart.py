"""图表推断：优先采用 LLM 给出的合法配置，否则按结果列规则推断。"""

from __future__ import annotations

import re
from typing import Any

from app.schemas import ChartSpec

_TIME_NAME_HINT = re.compile(r"(month|quarter|week|day|date|year|时间|日期|月份|季度)", re.IGNORECASE)
_TIME_VALUE_HINT = re.compile(r"^\d{4}(-\d{2}){0,2}")
_SHARE_HINTS = ("占比", "比例", "份额", "分布", "构成")


def _numeric_columns(columns: list[dict[str, str]], rows: list[list[Any]]) -> list[str]:
    result: list[str] = []
    for index, column in enumerate(columns):
        if column.get("type") == "number":
            result.append(column["name"])
            continue
        values = [row[index] for row in rows if index < len(row) and row[index] is not None]
        if values and all(isinstance(value, (int, float)) for value in values):
            result.append(column["name"])
    return result


def _is_time_column(name: str, values: list[Any]) -> bool:
    if _TIME_NAME_HINT.search(name):
        return True
    sample = [value for value in values if isinstance(value, str)][:5]
    return bool(sample) and sum(bool(_TIME_VALUE_HINT.match(value)) for value in sample) >= len(sample) / 2


def infer_chart(
    question: str,
    columns: list[dict[str, str]],
    rows: list[list[Any]],
    llm_chart: dict[str, Any] | None,
) -> ChartSpec | None:
    """返回可直接交给前端的图表配置；无合适图表时返回 None（只展示表格）。"""

    if not rows or not columns:
        return None
    column_names = [column["name"] for column in columns]
    numeric = _numeric_columns(columns, rows)

    if not numeric:
        return None
    if len(rows) == 1:
        return ChartSpec(type="kpi", x=None, y=numeric, source="rule")

    # 多个文本列意味着结果有多个维度，固定 x/y 的简单图表会误导，直接只展示表格。
    string_columns = [name for name in column_names if name not in numeric]
    if len(string_columns) > 1:
        return None

    if llm_chart:
        chart_type = llm_chart.get("type")
        x = llm_chart.get("x")
        y = llm_chart.get("y")
        if (
            chart_type in {"line", "bar", "pie"}
            and isinstance(x, str)
            and x in column_names
            and isinstance(y, list)
            and y
            and all(isinstance(item, str) and item in column_names for item in y)
            and all(item in numeric for item in y)
        ):
            return ChartSpec(type=chart_type, x=x, y=list(y), source="llm")

    if not string_columns:
        return None
    x = string_columns[0]
    x_index = column_names.index(x)
    x_values = [row[x_index] for row in rows if x_index < len(row)]
    y = [name for name in numeric if name != x]

    if _is_time_column(x, x_values):
        chart_type = "line"
    elif any(hint in question for hint in _SHARE_HINTS) and len(y) == 1 and len(rows) <= 20:
        chart_type = "pie"
    else:
        chart_type = "bar"
    return ChartSpec(type=chart_type, x=x, y=y, source="rule")