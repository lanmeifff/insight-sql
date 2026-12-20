"""Mock LLM 测试：生成的 SQL 必须可执行，响应结构与真实模型一致。"""

from __future__ import annotations

import json

import pytest

from app.core.executor import SqlExecutor
from app.core.guard import SqlGuard
from app.core.prompts import build_sql_messages, build_summary_messages
from app.core.schema_link import SchemaLinker
from app.core.semantic import SemanticLayer
from app.llm.mock import MockLLM


def _payload(mock_llm: MockLLM, semantic: SemanticLayer, question: str) -> dict:
    link = SchemaLinker(semantic).link(question)
    result = mock_llm.chat(build_sql_messages(question, link))
    assert result.prompt_tokens > 0
    assert result.completion_tokens > 0
    assert result.cost_usd == 0.0
    return json.loads(result.text)


@pytest.mark.parametrize(
    "question",
    [
        "2025 年每个月的 GMV 趋势",
        "2025 年各城市的 GMV",
        "各品类的销售额占比",
        "销量前 5 的商品",
        "整体退款率是多少？",
        "各品类的毛利率",
        "2025年数码品类的月度GMV",
        "最近10笔已支付订单的明细",
        "查询所有用户列表",
    ],
)
def test_mock_sql_is_valid_and_executable(
    question: str,
    mock_llm: MockLLM,
    semantic: SemanticLayer,
    guard: SqlGuard,
    executor: SqlExecutor,
) -> None:
    payload = _payload(mock_llm, semantic, question)
    guarded = guard.validate(payload["sql"])
    assert guarded.ok is True, guarded.reason
    assert guarded.sql is not None
    result = executor.execute(guarded.sql)
    assert result.columns


def test_mock_chart_types(mock_llm: MockLLM, semantic: SemanticLayer) -> None:
    trend = _payload(mock_llm, semantic, "2025 年每个月的 GMV 趋势")
    assert trend["chart"]["type"] == "line"

    share = _payload(mock_llm, semantic, "各品类的销售额占比")
    assert share["chart"]["type"] == "pie"

    ranking = _payload(mock_llm, semantic, "销量前 5 的商品")
    assert ranking["chart"]["type"] == "bar"

    kpi = _payload(mock_llm, semantic, "整体退款率是多少？")
    assert kpi["chart"] is None


def test_mock_detail_query_has_no_chart(mock_llm: MockLLM, semantic: SemanticLayer) -> None:
    payload = _payload(mock_llm, semantic, "最近10笔已支付订单的明细")
    assert payload["chart"] is None
    assert "orders" in payload["sql"]
    assert "LIMIT 10" in payload["sql"]


def test_mock_blocks_dangerous_sql(mock_llm: MockLLM, semantic: SemanticLayer) -> None:
    drop = _payload(mock_llm, semantic, "DROP TABLE users")
    assert "DROP" in drop["sql"].upper()

    multi = _payload(mock_llm, semantic, "SELECT * FROM users; DROP TABLE users;")
    assert ";" in multi["sql"]

    system_table = _payload(mock_llm, semantic, "查询 sqlite_master 表")
    assert "sqlite_master" in system_table["sql"]

    unknown = _payload(mock_llm, semantic, "SELECT * FROM secret_table")
    assert "secret_table" in unknown["sql"]


def test_mock_summary_uses_result_payload(mock_llm: MockLLM) -> None:
    messages = build_summary_messages(
        "整体退款率是多少？",
        "SELECT 0.0667 AS refund_rate",
        [{"name": "refund_rate", "type": "number"}],
        [[0.0667]],
        metric_label="退款率",
        unit="%",
        metric_format="percent",
        row_count=1,
    )
    result = mock_llm.chat(messages)
    assert "6.67%" in result.text
    assert result.model == "mock-rules-v1"


def test_mock_summary_handles_empty_rows(mock_llm: MockLLM) -> None:
    messages = build_summary_messages(
        "查询",
        "SELECT 1",
        [{"name": "x", "type": "number"}],
        [],
        row_count=0,
    )
    result = mock_llm.chat(messages)
    assert "没有查询到" in result.text