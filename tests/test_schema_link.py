"""Schema Linking 测试：表选择、token 裁剪与降级行为。"""

from __future__ import annotations

from app.core.schema_link import SchemaLinker
from app.core.semantic import SemanticLayer


def test_link_selects_relevant_tables(semantic: SemanticLayer) -> None:
    result = SchemaLinker(semantic).link("2025 年各城市的 GMV")
    assert result.tables == ["users", "orders"]
    assert "gmv" in result.metrics
    assert "city" in result.dimensions
    assert result.linked_tokens < result.full_tokens
    assert result.saved_percent > 0


def test_link_includes_join_dependencies(semantic: SemanticLayer) -> None:
    result = SchemaLinker(semantic).link("各品类的毛利率")
    assert {"orders", "order_items", "products"} <= set(result.tables)
    assert "gross_margin_rate" in result.metrics


def test_link_unknown_question_falls_back_to_full_schema(semantic: SemanticLayer) -> None:
    result = SchemaLinker(semantic).link("你好")
    assert set(result.tables) == set(semantic.tables)
    assert result.saved_percent == 0.0


def test_link_records_matched_terms(semantic: SemanticLayer) -> None:
    result = SchemaLinker(semantic).link("各城市的订单数")
    assert any("城市" in term for term in result.matched_terms)
    assert "订单数" in result.matched_terms


def test_linked_prompt_mentions_alias_convention(semantic: SemanticLayer) -> None:
    result = SchemaLinker(semantic).link("整体退款率")
    assert "orders → o" in result.linked_schema
    assert "refunds → r" in result.linked_schema