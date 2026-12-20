"""语义层测试：指标/维度解析、join 路径与 prompt 渲染。"""

from __future__ import annotations

from app.core.semantic import SemanticLayer


def test_metric_synonyms_resolve(semantic: SemanticLayer) -> None:
    matches = semantic.resolve_metrics("2025 年成交额趋势")
    assert matches[0].name == "gmv"

    refund = semantic.resolve_metrics("整体退款率是多少")
    assert refund[0].name == "refund_rate"

    repurchase = semantic.resolve_metrics("复购用户比例")
    assert repurchase[0].name == "repurchase_rate"


def test_dimension_synonyms_resolve(semantic: SemanticLayer) -> None:
    names = {match.name for match in semantic.resolve_dimensions("各城市每月的 GMV")}
    assert {"city", "month"} <= names


def test_table_keyword_resolution(semantic: SemanticLayer) -> None:
    tables = semantic.resolve_tables("列出退款原因和各城市的用户")
    assert "refunds" in tables
    assert "users" in tables


def test_join_path_completes_intermediate_table(semantic: SemanticLayer) -> None:
    path = semantic.join_path("orders", "products")
    assert len(path) == 2
    tables = {relation.from_table for relation in path} | {
        relation.to_table for relation in path
    }
    assert "order_items" in tables


def test_relationships_between_selected_tables(semantic: SemanticLayer) -> None:
    lines = semantic.relationships_between(["orders", "users", "refunds"])
    assert any("users" in line for line in lines)
    assert any("refunds" in line for line in lines)


def test_render_linked_schema_is_smaller(semantic: SemanticLayer) -> None:
    full = semantic.render_full_schema()
    linked = semantic.render_linked_schema(["orders"], ["gmv"], ["month"])
    assert len(linked) < len(full)
    assert "orders" in linked
    assert "gmv" in linked
    assert semantic.estimate_tokens(linked) < semantic.estimate_tokens(full)


def test_catalog_contains_core_entities(semantic: SemanticLayer) -> None:
    catalog = semantic.catalog()
    assert len(catalog.tables) == 5
    assert len(catalog.metrics) >= 8
    assert len(catalog.dimensions) >= 6
    assert len(catalog.examples) >= 3
    metric_names = {metric.name for metric in catalog.metrics}
    assert {"gmv", "refund_rate", "repurchase_rate", "gross_margin_rate"} <= metric_names