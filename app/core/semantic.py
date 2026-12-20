"""语义层：加载 config/semantic.yml，提供指标/维度解析、join 路径与 prompt 渲染。"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.schemas import (
    CatalogDimension,
    CatalogMetric,
    CatalogOut,
    CatalogTable,
)


class SemanticConfigError(RuntimeError):
    """语义配置缺失或格式错误。"""


class ColumnSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    type: str
    description: str = ""


class TableSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    description: str
    keywords: list[str] = Field(default_factory=list)
    columns: list[ColumnSpec]


class RelationshipSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_table: str
    from_column: str
    to_table: str
    to_column: str
    join_type: str = "inner"


class MetricSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    synonyms: list[str] = Field(default_factory=list)
    expression: str | None = None
    base_table: str
    requires: list[str] = Field(default_factory=list)
    default_aggregation: str = "sum"
    unit: str = ""
    format: str = "number"
    filter: str | None = None
    description: str = ""
    sql_template: str | None = None


class DimensionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    synonyms: list[str] = Field(default_factory=list)
    expression: str
    requires: list[str] = Field(default_factory=list)
    type: str = "category"


class SemanticFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    database: dict[str, Any] = Field(default_factory=dict)
    tables: list[TableSpec]
    relationships: list[RelationshipSpec]
    metrics: list[MetricSpec]
    dimensions: list[DimensionSpec]
    examples: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Match:
    """关键词命中结果，score 为命中词长度，用于多义词时取更具体的一方。"""

    name: str
    term: str
    score: int


class SemanticLayer:
    """配置的只读视图 + 解析辅助。实例在应用启动时构建一次。"""

    def __init__(self, data: SemanticFile) -> None:
        self._data = data
        self.tables: dict[str, TableSpec] = {table.name: table for table in data.tables}
        self.metrics: dict[str, MetricSpec] = {metric.name: metric for metric in data.metrics}
        self.dimensions: dict[str, DimensionSpec] = {
            dimension.name: dimension for dimension in data.dimensions
        }
        self.relationships = list(data.relationships)
        self.examples = list(data.examples)

        aliases = set(self.tables)
        for relationship in self.relationships:
            aliases.add(relationship.from_table)
            aliases.add(relationship.to_table)
        self.table_names: tuple[str, ...] = tuple(self.tables)

    # --------------------------------------------------------------- loading
    @classmethod
    def load(cls, path: Path) -> SemanticLayer:
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise SemanticConfigError(f"语义配置文件不存在：{path}") from exc
        except yaml.YAMLError as exc:
            raise SemanticConfigError(f"语义配置 YAML 解析失败：{exc}") from exc
        if not isinstance(raw, dict):
            raise SemanticConfigError("语义配置根节点必须是对象")
        try:
            return cls(SemanticFile.model_validate(raw))
        except Exception as exc:  # pydantic ValidationError
            raise SemanticConfigError(f"语义配置字段校验失败：{exc}") from exc

    # --------------------------------------------------------------- lookup
    def metric(self, name: str) -> MetricSpec:
        try:
            return self.metrics[name]
        except KeyError as exc:
            raise SemanticConfigError(f"未知指标：{name}") from exc

    def dimension(self, name: str) -> DimensionSpec:
        try:
            return self.dimensions[name]
        except KeyError as exc:
            raise SemanticConfigError(f"未知维度：{name}") from exc

    def table(self, name: str) -> TableSpec:
        try:
            return self.tables[name]
        except KeyError as exc:
            raise SemanticConfigError(f"未知表：{name}") from exc

    @staticmethod
    def _contains(question: str, term: str) -> bool:
        if not term:
            return False
        return term.lower() in question.lower()

    def resolve_metrics(self, question: str) -> list[Match]:
        matches: list[Match] = []
        for metric in self.metrics.values():
            candidates = [metric.label, *metric.synonyms]
            best = max(
                (term for term in candidates if self._contains(question, term)),
                key=len,
                default=None,
            )
            if best is not None:
                matches.append(Match(metric.name, best, len(best)))
        return sorted(matches, key=lambda item: (-item.score, item.name))

    def resolve_dimensions(self, question: str) -> list[Match]:
        matches: list[Match] = []
        for dimension in self.dimensions.values():
            candidates = [dimension.label, *dimension.synonyms]
            best = max(
                (term for term in candidates if self._contains(question, term)),
                key=len,
                default=None,
            )
            if best is not None:
                matches.append(Match(dimension.name, best, len(best)))
        return sorted(matches, key=lambda item: (-item.score, item.name))

    def resolve_tables(self, question: str) -> list[str]:
        hits: list[str] = []
        for table in self.tables.values():
            if any(self._contains(question, keyword) for keyword in table.keywords):
                hits.append(table.name)
        return hits

    # -------------------------------------------------------------- join path
    def _adjacency(self) -> dict[str, list[RelationshipSpec]]:
        graph: dict[str, list[RelationshipSpec]] = {name: [] for name in self.tables}
        for relationship in self.relationships:
            graph.setdefault(relationship.from_table, []).append(relationship)
            graph.setdefault(relationship.to_table, []).append(relationship)
        return graph

    def join_path(self, from_table: str, to_table: str) -> list[RelationshipSpec]:
        """BFS 返回连接两表所需的关系列表（可为空表示同表）。"""

        if from_table == to_table:
            return []
        graph = self._adjacency()
        if from_table not in graph or to_table not in graph:
            raise SemanticConfigError(f"表不在关系图中：{from_table} / {to_table}")

        queue: deque[tuple[str, list[RelationshipSpec]]] = deque([(from_table, [])])
        visited = {from_table}
        while queue:
            current, path = queue.popleft()
            for relationship in graph[current]:
                neighbour = (
                    relationship.to_table
                    if relationship.from_table == current
                    else relationship.from_table
                )
                if neighbour in visited:
                    continue
                new_path = [*path, relationship]
                if neighbour == to_table:
                    return new_path
                visited.add(neighbour)
                queue.append((neighbour, new_path))
        raise SemanticConfigError(f"找不到 {from_table} 到 {to_table} 的 join 路径")

    def relationships_between(self, tables: list[str]) -> list[str]:
        """渲染选中表之间的 join 条件，供 prompt 使用。"""

        chosen = set(tables)
        lines: list[str] = []
        for relationship in self.relationships:
            if relationship.from_table in chosen and relationship.to_table in chosen:
                lines.append(
                    f"{relationship.from_table}.{relationship.from_column} = "
                    f"{relationship.to_table}.{relationship.to_column}"
                    f"（{relationship.join_type} join）"
                )
        return lines

    # ---------------------------------------------------------------- render
    @staticmethod
    def estimate_tokens(text: str) -> int:
        """无第三方 tokenizer 时的保守估算：中英混合约 3 字符 ≈ 1 token。"""
        return max(1, math.ceil(len(text) / 3))

    def render_table(self, name: str) -> str:
        table = self.table(name)
        lines = [f"### {table.name}（{table.label}）：{table.description}"]
        for column in table.columns:
            lines.append(f"- {column.name} ({column.type})：{column.description}")
        return "\n".join(lines)

    def render_metric(self, name: str) -> str:
        metric = self.metric(name)
        expression = metric.expression or "见 sql_template（仅支持整体口径）"
        detail = (
            f"- {metric.name}（{metric.label}，单位 {metric.unit}）：{expression}；"
            f"口径：{metric.description}"
        )
        if metric.filter:
            detail += f"；默认过滤：{metric.filter}"
        if metric.sql_template:
            detail += "；该指标为模板指标，问题无维度时可直接使用模板 SQL"
        return detail

    def render_dimension(self, name: str) -> str:
        dimension = self.dimension(name)
        return f"- {dimension.name}（{dimension.label}）：{dimension.expression}"

    def render_full_schema(self) -> str:
        blocks = ["## 数据表"]
        blocks.extend(self.render_table(name) for name in self.table_names)
        blocks.append("## 指标")
        blocks.extend(self.render_metric(name) for name in self.metrics)
        blocks.append("## 维度")
        blocks.extend(self.render_dimension(name) for name in self.dimensions)
        relationships = self.relationships_between(list(self.table_names))
        if relationships:
            blocks.append("## 表关系")
            blocks.extend(f"- {line}" for line in relationships)
        blocks.append(self.alias_legend)
        return "\n".join(blocks)

    def render_linked_schema(
        self,
        tables: list[str],
        metrics: list[str],
        dimensions: list[str],
    ) -> str:
        blocks = ["## 相关数据表"]
        for name in tables:
            if name in self.tables:
                blocks.append(self.render_table(name))
        if metrics:
            blocks.append("## 可用指标")
            blocks.extend(self.render_metric(name) for name in metrics if name in self.metrics)
        if dimensions:
            blocks.append("## 可用维度")
            blocks.extend(
                self.render_dimension(name) for name in dimensions if name in self.dimensions
            )
        relationships = self.relationships_between(tables)
        if relationships:
            blocks.append("## 表关系")
            blocks.extend(f"- {line}" for line in relationships)
        blocks.append(self.alias_legend)
        return "\n".join(blocks)

    @property
    def alias_legend(self) -> str:
        return (
            "## 表别名约定\n"
            "- orders → o\n- users → u\n- products → p\n"
            "- order_items → oi\n- refunds → r\n"
            "指标/维度表达式中已固定使用上述别名，生成 SQL 时请保持一致。"
        )

    # ----------------------------------------------------------------- API
    def catalog(self, examples: list[str] | None = None) -> CatalogOut:
        return CatalogOut(
            tables=[
                CatalogTable(
                    name=table.name,
                    label=table.label,
                    description=table.description,
                    columns=[column.model_dump() for column in table.columns],
                )
                for table in self.tables.values()
            ],
            metrics=[
                CatalogMetric(
                    name=metric.name,
                    label=metric.label,
                    synonyms=metric.synonyms,
                    unit=metric.unit,
                    description=metric.description,
                    expression=metric.expression,
                )
                for metric in self.metrics.values()
            ],
            dimensions=[
                CatalogDimension(
                    name=dimension.name,
                    label=dimension.label,
                    synonyms=dimension.synonyms,
                    type=dimension.type,
                )
                for dimension in self.dimensions.values()
            ],
            relationships=[
                {
                    "from": f"{rel.from_table}.{rel.from_column}",
                    "to": f"{rel.to_table}.{rel.to_column}",
                    "join_type": rel.join_type,
                }
                for rel in self.relationships
            ],
            examples=examples if examples is not None else self.examples,
        )