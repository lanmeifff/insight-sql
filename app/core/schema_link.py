"""Schema Linking：按问题裁剪 schema，控制 prompt 体积并记录 token 节省。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from app.core.semantic import Match, SemanticLayer


@dataclass(slots=True)
class SchemaLinkResult:
    tables: list[str] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)
    dimensions: list[str] = field(default_factory=list)
    matched_terms: list[str] = field(default_factory=list)
    linked_schema: str = ""
    full_schema: str = ""
    linked_tokens: int = 0
    full_tokens: int = 0
    saved_percent: float = 0.0

    @property
    def tables_text(self) -> str:
        return ", ".join(self.tables)


class SchemaLinker:
    """规则版 schema linking：指标/维度/表关键词 + join 路径补全。"""

    def __init__(self, semantic: SemanticLayer) -> None:
        self.semantic = semantic

    def link(self, question: str) -> SchemaLinkResult:
        semantic = self.semantic
        metric_matches: list[Match] = semantic.resolve_metrics(question)
        dimension_matches: list[Match] = semantic.resolve_dimensions(question)
        table_hints = semantic.resolve_tables(question)

        metric_names = self._unique(match.name for match in metric_matches)
        dimension_names = self._unique(match.name for match in dimension_matches)
        matched_terms = self._unique(
            [match.term for match in metric_matches] + [match.term for match in dimension_matches]
        )

        selected: list[str] = []
        base_tables: list[str] = []
        for name in metric_names:
            metric = semantic.metric(name)
            base_tables.append(metric.base_table)
            selected.append(metric.base_table)
            selected.extend(metric.requires)
        for name in dimension_names:
            selected.extend(semantic.dimension(name).requires)
        selected.extend(table_hints)

        if not base_tables:
            base_tables = [table_hints[0]] if table_hints else ["orders"]
        base_table = next((name for name in base_tables if name in semantic.tables), None)
        if base_table is None:
            base_table = semantic.table_names[0]

        # 补全 join 路径上的中间表，例如 orders -> products 需要 order_items。
        for target in list(selected):
            if target in semantic.tables:
                for relation in semantic.join_path(base_table, target):
                    selected.append(relation.from_table)
                    selected.append(relation.to_table)

        if not selected:
            selected = list(semantic.table_names)

        tables = [name for name in semantic.table_names if name in set(selected)]
        if not tables:
            tables = list(semantic.table_names)

        prompt_metrics = (
            metric_names if metric_names else list(semantic.metrics)
        )
        prompt_dimensions = list(semantic.dimensions)

        linked_schema = semantic.render_linked_schema(tables, prompt_metrics, prompt_dimensions)
        full_schema = semantic.render_full_schema()
        linked_tokens = semantic.estimate_tokens(linked_schema)
        full_tokens = semantic.estimate_tokens(full_schema)
        saved_percent = 0.0
        if full_tokens > 0:
            saved_percent = round(max(0.0, (full_tokens - linked_tokens) / full_tokens * 100), 1)

        return SchemaLinkResult(
            tables=tables,
            metrics=prompt_metrics,
            dimensions=prompt_dimensions,
            matched_terms=matched_terms,
            linked_schema=linked_schema,
            full_schema=full_schema,
            linked_tokens=linked_tokens,
            full_tokens=full_tokens,
            saved_percent=saved_percent,
        )

    @staticmethod
    def _unique(items: Iterable[str]) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for item in items:
            if item not in seen:
                seen.add(item)
                ordered.append(item)
        return ordered