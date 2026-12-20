"""Prompt 编排。所有 prompt 集中在此，便于对照 trace 复现与迭代。"""

from __future__ import annotations

import json
from typing import Any

from app.core.schema_link import SchemaLinkResult

SQL_SYSTEM_PROMPT = """你是 InsightSQL 的 SQL 生成器，服务对象是业务分析师。

## 硬性规则
1. 只输出**一条** SQLite SELECT（或 UNION SELECT）查询，只读；禁止 DDL/DML/PRAGMA/ATTACH/事务等语句。
2. 只能使用下面列出的表和字段，不能查询 sqlite_master 等系统表。
3. 指标口径必须优先采用「可用指标」中的表达式；时间字段使用订单的 created_at。
4. 结果最多 200 行，除非问题要求排名（前 N），否则不要随意加 LIMIT 之外的过滤。
5. 输出必须是严格 JSON，禁止 Markdown 代码围栏，格式：
{{"sql": "SELECT ...", "title": "结果标题（中文，<=20 字）", "chart": {{"type": "line|bar|pie", "x": "列名", "y": ["列名"]}}, "explanation": "为什么这样查（中文，1-2 句）"}}
6. chart.x / chart.y 必须是 SQL 结果中的列名；单值 KPI 或不需要图表时 chart 为 null。
7. 优先使用中文语义的列别名，例如 month、city、gmv、refund_rate。

## 可用语义
{schema}

## 示例输出
{{"sql": "SELECT strftime('%Y-%m', o.created_at) AS month, ROUND(SUM(o.total_amount), 2) AS gmv FROM orders o WHERE o.status = 'paid' GROUP BY 1 ORDER BY 1 LIMIT 200", "title": "GMV 月度趋势", "chart": {{"type": "line", "x": "month", "y": ["gmv"]}}, "explanation": "按自然月聚合已支付订单的成交总额。"}}
"""

SUMMARY_SYSTEM_PROMPT = """你是数据分析师。根据用户问题与查询结果，用中文写 2-3 句业务解读。
要求：直接陈述关键数字与结论，不要复述 SQL，不要编造结果中没有的信息，不要使用 Markdown。
如果结果为空，明确说明没有符合条件的数据。"""


def build_sql_messages(question: str, link: SchemaLinkResult) -> list[dict[str, str]]:
    system = SQL_SYSTEM_PROMPT.format(schema=link.linked_schema)
    user = (
        f"问题：{question}\n\n"
        f"本次允许使用的表：{', '.join(link.tables)}\n"
        "请输出严格 JSON。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def build_retry_messages(
    messages: list[dict[str, str]],
    *,
    last_sql: str,
    error: str,
) -> list[dict[str, str]]:
    """把上一次 SQL 与可读错误回填，触发模型自纠错。"""

    feedback = (
        "上一次输出未通过校验或执行失败，请修复后重新输出严格 JSON。\n"
        f"上一次 SQL：\n{last_sql}\n"
        f"错误信息：{error}\n"
        "注意：只能使用给定的表和字段；只允许单条 SELECT；列名必须真实存在。"
    )
    return [*messages, {"role": "user", "content": feedback}]


def build_summary_messages(
    question: str,
    sql: str,
    columns: list[dict[str, str]],
    rows: list[list[Any]],
    *,
    metric_label: str = "",
    unit: str = "",
    metric_format: str = "number",
    row_count: int = 0,
) -> list[dict[str, str]]:
    payload = {
        "question": question,
        "sql": sql,
        "columns": columns,
        "row_count": row_count,
        "rows_preview": rows[:20],
        "metric": {"label": metric_label, "unit": unit, "format": metric_format},
    }
    user = (
        "请总结以下查询结果：\nRESULT_JSON:\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    return [
        {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]