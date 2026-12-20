"""API 与链路共享的 Pydantic v2 数据模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ChartType = Literal["line", "bar", "pie", "kpi"]


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500, description="自然语言问题")
    session_id: str | None = Field(default=None, max_length=64, description="前端会话标识")

    @field_validator("question")
    @classmethod
    def _strip_question(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("问题不能为空")
        return stripped


class ColumnInfo(BaseModel):
    name: str
    type: str


class ChartSpec(BaseModel):
    type: ChartType
    x: str | None = None
    y: list[str] = Field(default_factory=list)
    source: Literal["llm", "rule"] = "rule"


class SchemaLinkInfo(BaseModel):
    tables: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    matched_terms: list[str] = Field(default_factory=list)
    linked_tokens: int = 0
    full_tokens: int = 0
    saved_percent: float = 0.0


class TokenUsage(BaseModel):
    prompt: int = 0
    completion: int = 0
    total: int = 0
    cost_usd: float = 0.0


class QueryResult(BaseModel):
    run_id: int
    question: str
    status: Literal["success"] = "success"
    title: str
    sql: str
    explanation: str
    summary: str
    columns: list[ColumnInfo]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = False
    chart: ChartSpec | None = None
    schema_link: SchemaLinkInfo
    provider: str
    model: str
    tokens: TokenUsage
    latency_ms: int
    attempts: int
    schema_link_token_saving: float = 0.0


class RunSummary(BaseModel):
    id: int
    question: str
    status: str
    title: str | None = None
    provider: str
    model: str
    total_tokens: int
    latency_ms: int
    created_at: datetime


class StepInfo(BaseModel):
    seq: int
    name: str
    label: str
    status: str
    detail: dict[str, Any] | None = None
    error: str | None = None
    duration_ms: int


class RunDetail(BaseModel):
    run: RunSummary
    sql: str | None = None
    summary: str | None = None
    error_code: int | None = None
    error_message: str | None = None
    attempts: int = 0
    schema_link: SchemaLinkInfo | None = None
    chart: ChartSpec | None = None
    rows: list[list[Any]] = Field(default_factory=list)
    columns: list[ColumnInfo] = Field(default_factory=list)
    steps: list[StepInfo] = Field(default_factory=list)


class HealthInfo(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    provider: str
    model: str
    business_db_ready: bool
    runs_recorded: int


class CatalogTable(BaseModel):
    name: str
    label: str
    description: str
    columns: list[dict[str, str]]


class CatalogMetric(BaseModel):
    name: str
    label: str
    synonyms: list[str]
    unit: str
    description: str
    expression: str | None = None


class CatalogDimension(BaseModel):
    name: str
    label: str
    synonyms: list[str]
    type: str


class CatalogOut(BaseModel):
    tables: list[CatalogTable]
    metrics: list[CatalogMetric]
    dimensions: list[CatalogDimension]
    relationships: list[dict[str, str]]
    examples: list[str]