"""Mock LLM：离线规则引擎，用于零配置演示与 CI。

它**不是**真实模型：仅根据语义层与问题中的关键词拼装确定性 SQL，覆盖示例
与 golden set 的题型。README 与前端均明确标注这一点。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.core.semantic import DimensionSpec, MetricSpec, SemanticLayer
from app.llm.base import LLMClient, LLMResult

_MODEL_NAME = "mock-rules-v1"
_PROVIDER = "mock"

_ALIASES = {
    "orders": "o",
    "users": "u",
    "products": "p",
    "order_items": "oi",
    "refunds": "r",
}

_CITIES = ("北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京")
_REGIONS = ("华北", "华东", "华南", "西南", "华中")
_CATEGORIES = ("数码", "服饰", "家居", "美妆", "食品")
_STATUS_WORDS = {
    "已支付": "paid",
    "支付成功": "paid",
    "已完成": "paid",
    "有效订单": "paid",
    "已退款": "refunded",
    "已取消": "cancelled",
    "取消订单": "cancelled",
}
_TREND_WORDS = ("趋势", "走势", "变化", "逐月", "每月", "按月", "月度", "各月", "月份")
_SHARE_WORDS = ("占比", "比例", "份额", "分布", "构成")
_TIME_DIMENSIONS = frozenset({"month", "quarter"})

_TIME_REQUIRES = ["orders"]
_DETAIL_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("退款", "退货", "售后"), "refunds"),
    (("用户", "客户", "画像"), "users"),
    (("商品", "产品"), "products"),
    (("订单", "交易"), "orders"),
    (("订单明细", "商品行", "明细表"), "order_items"),
)
_DETAIL_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "orders": [
        ("o.id", "order_id"),
        ("o.user_id", "user_id"),
        ("o.status", "status"),
        ("o.total_amount", "total_amount"),
        ("o.created_at", "created_at"),
    ],
    "users": [
        ("u.id", "user_id"),
        ("u.name", "name"),
        ("u.city", "city"),
        ("u.region", "region"),
        ("u.age", "age"),
        ("u.created_at", "created_at"),
    ],
    "products": [
        ("p.id", "product_id"),
        ("p.name", "name"),
        ("p.category", "category"),
        ("p.price", "price"),
        ("p.stock", "stock"),
    ],
    "order_items": [
        ("oi.id", "item_id"),
        ("oi.order_id", "order_id"),
        ("oi.product_id", "product_id"),
        ("oi.quantity", "quantity"),
        ("oi.unit_price", "unit_price"),
    ],
    "refunds": [
        ("r.id", "refund_id"),
        ("r.order_id", "order_id"),
        ("r.amount", "amount"),
        ("r.reason", "reason"),
        ("r.created_at", "created_at"),
    ],
}
_DETAIL_LABELS = {
    "orders": "订单",
    "users": "用户",
    "products": "商品",
    "order_items": "订单明细",
    "refunds": "退款",
}

_DANGER_RE = re.compile(
    r"(?i)\b(drop|delete|update|insert|alter|create|attach|detach|pragma|vacuum|replace"
    r"|load_extension|readfile|writefile|sqlite_master|sqlite_schema)\b"
)
_SQL_START_RE = re.compile(
    r"(?i)\b(select|with|pragma|drop|delete|update|insert|attach|alter|create|replace|vacuum)\b"
)
_SQL_ALLOWED_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-*.,;()'\"= <>!%+/|\n\t"
)
_QUESTION_RE = re.compile(r"问题：(.+?)(?:\n\n|$)", re.DOTALL)


@dataclass(slots=True)
class _Filter:
    sql: str
    requires: list[str]
    description: str
    kind: str
    value: str = ""


@dataclass(slots=True)
class _Plan:
    metric: MetricSpec | None = None
    dimensions: list[DimensionSpec] = field(default_factory=list)
    filters: list[_Filter] = field(default_factory=list)
    top_n: int | None = None
    descending: bool = True
    detail_table: str | None = None
    detail_limit: int = 10
    fallback_note: str | None = None
    skip_metric_filter: bool = False


class MockLLM(LLMClient):
    """规则驱动的离线 LLM。响应格式与真实模型完全一致（严格 JSON）。"""

    provider = _PROVIDER
    model = _MODEL_NAME

    def __init__(self, semantic: SemanticLayer, *, max_rows: int = 200) -> None:
        self.semantic = semantic
        self.max_rows = max_rows

    # ------------------------------------------------------------------ chat
    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: dict[str, Any] | None = None,
    ) -> LLMResult:
        del response_format
        if self._is_summary_request(messages):
            text = self._summarize(messages)
        else:
            question = self._extract_question(messages)
            text = json.dumps(self._build_payload(question), ensure_ascii=False)
        return LLMResult(
            text=text,
            prompt_tokens=self.count_message_tokens(messages),
            completion_tokens=self.estimate_tokens(text),
            model=self.model,
            provider=self.provider,
            cost_usd=0.0,
        )

    @staticmethod
    def _is_summary_request(messages: list[dict[str, str]]) -> bool:
        return any("RESULT_JSON:" in message.get("content", "") for message in messages)

    @staticmethod
    def _extract_question(messages: list[dict[str, str]]) -> str:
        for message in messages:
            if message.get("role") != "user":
                continue
            match = _QUESTION_RE.search(message.get("content", ""))
            if match:
                return match.group(1).strip()
        for message in reversed(messages):
            if message.get("role") == "user":
                return message.get("content", "").strip()
        return ""

    # --------------------------------------------------------------- payload
    def _build_payload(self, question: str) -> dict[str, Any]:
        danger_sql = self._danger_sql(question)
        if danger_sql:
            return {
                "sql": danger_sql,
                "title": "被护栏拦截的请求",
                "chart": None,
                "explanation": "该请求包含非只读或越权 SQL，交由 SQL 护栏拦截。",
            }

        plan = self._plan(question)
        if plan.detail_table is not None:
            sql = self._build_detail_sql(plan)
            label = _DETAIL_LABELS.get(plan.detail_table, plan.detail_table)
            title = label if label.endswith("明细") else f"{label}明细"
            explanation = f"查询{label}明细，按时间倒序返回最近 {plan.detail_limit} 条。"
            return {"sql": sql, "title": title, "chart": None, "explanation": explanation}

        metric = plan.metric
        assert metric is not None
        if metric.expression is None and metric.sql_template:
            return self._template_payload(metric)
        sql = self._build_metric_sql(plan)
        title = self._title(plan)
        chart = self._chart(plan, question)
        explanation = self._explanation(plan)
        return {"sql": sql, "title": title, "chart": chart, "explanation": explanation}

    def _template_payload(self, metric: MetricSpec) -> dict[str, Any]:
        assert metric.sql_template is not None
        return {
            "sql": metric.sql_template.strip(),
            "title": f"整体{metric.label}",
            "chart": None,
            "explanation": f"使用预置口径计算整体{metric.label}（该指标为模板指标，仅支持整体口径）。",
        }

    # -------------------------------------------------------------- planning
    def _plan(self, question: str) -> _Plan:
        filters, masked, status_explicit = self._detect_filters(question)
        metric = self._pick_metric(question)
        top_n, descending = self._detect_top_n(question)
        if metric is None:
            detail_table = self._detect_detail_table(question)
            if detail_table is None and any(
                keyword in question for keyword in ("明细", "列出", "最近", "查询", "哪些", "记录")
            ):
                detail_table = "orders"
            if detail_table is not None:
                return _Plan(
                    detail_table=detail_table,
                    filters=filters,
                    detail_limit=self._detect_detail_limit(question),
                )
            metric = self.semantic.metric("gmv")
            return _Plan(
                metric=metric,
                filters=filters,
                fallback_note="未识别到明确指标，已降级展示整体成交总额。",
                skip_metric_filter=status_explicit,
            )

        dimensions = self._pick_dimensions(masked)
        if metric.expression is None:
            return _Plan(metric=metric, filters=filters)
        if not dimensions:
            top_n = None
        if any(dimension.name in {"category", "product"} for dimension in dimensions) and (
            metric.base_table == "orders" and "order_items" not in metric.requires
        ):
            return _Plan(
                metric=metric,
                filters=filters,
                fallback_note=(
                    f"{metric.label}以订单为统计粒度，无法直接按商品/品类拆分，"
                    "已返回整体口径。"
                ),
                skip_metric_filter=status_explicit,
            )
        if descending and top_n is None and any(
            word in question for word in ("最低", "最少", "最差")
        ):
            top_n = 10
        return _Plan(
            metric=metric,
            dimensions=dimensions,
            filters=filters,
            top_n=top_n,
            descending=descending,
            skip_metric_filter=status_explicit,
        )

    @staticmethod
    def _detect_detail_limit(question: str) -> int:
        match = re.search(r"(?:最近|前)\s*(\d+)\s*[笔条个]?", question)
        if match is None:
            return 10
        return max(1, min(int(match.group(1)), 100))

    def _pick_metric(self, question: str) -> MetricSpec | None:
        matches = self.semantic.resolve_metrics(question)
        if not matches:
            return None
        lowered = question.lower()

        def sort_key(item: Any) -> tuple[int, int]:
            position = lowered.find(item.term.lower())
            return (position if position >= 0 else 10_000, -item.score)

        best = sorted(matches, key=sort_key)[0]
        return self.semantic.metric(best.name)

    def _pick_dimensions(self, question: str) -> list[DimensionSpec]:
        matches = self.semantic.resolve_dimensions(question)
        chosen = {match.name for match in matches}
        ordered = [
            dimension
            for dimension in self.semantic.dimensions.values()
            if dimension.name in chosen
        ]
        time_dims = [item for item in ordered if item.name in _TIME_DIMENSIONS]
        others = [item for item in ordered if item.name not in _TIME_DIMENSIONS]
        return time_dims + others

    def _detect_top_n(self, question: str) -> tuple[int | None, bool]:
        match = re.search(r"(?:排名前|前|top|TOP)\s*(\d+)", question, flags=re.IGNORECASE)
        if match is None:
            match = re.search(r"(?:最高|最低|最多|最少)的?\s*(\d+)\s*个?", question)
        top_n = int(match.group(1)) if match else None
        if top_n is None and any(word in question.lower() for word in ("排名", "top")):
            top_n = 10
        descending = not any(word in question for word in ("最低", "最少", "最差"))
        return top_n, descending

    def _detect_detail_table(self, question: str) -> str | None:
        for keywords, table in _DETAIL_HINTS:
            if any(keyword in question for keyword in keywords):
                return table
        return None

    # -------------------------------------------------------------- filters
    def _detect_filters(self, question: str) -> tuple[list[_Filter], str, bool]:
        filters: list[_Filter] = []
        masked = question
        status_explicit = False

        def consume(pattern: re.Pattern[str], builder: Any) -> None:
            nonlocal masked
            collected: list[_Filter] = []

            def repl(match: re.Match[str]) -> str:
                built = builder(match)
                if built is not None:
                    collected.append(built)
                return " "

            masked = pattern.sub(repl, masked)
            filters.extend(collected)

        year_month = re.compile(r"(20\d{2})\s*[-年]\s*(0?[1-9]|1[0-2])\s*月?")
        consume(
            year_month,
            lambda m: _Filter(
                sql=f"strftime('%Y-%m', o.created_at) = '{m.group(1)}-{int(m.group(2)):02d}'",
                requires=_TIME_REQUIRES,
                description=f"{m.group(1)}年{int(m.group(2))}月",
                kind="time",
            ),
        )

        quarter_chars = {"1": 1, "2": 2, "3": 3, "4": 4, "一": 1, "二": 2, "三": 3, "四": 4}

        def quarter_builder(match: re.Match[str]) -> _Filter:
            quarter_number = quarter_chars[match.group(2)]
            return _Filter(
                sql=(
                    "(strftime('%Y', o.created_at) || '-Q' || "
                    "CAST((CAST(strftime('%m', o.created_at) AS INTEGER) + 2) / 3 AS INTEGER))"
                    f" = '{match.group(1)}-Q{quarter_number}'"
                ),
                requires=_TIME_REQUIRES,
                description=f"{match.group(1)}年第{quarter_number}季度",
                kind="time",
            )

        quarter = re.compile(r"(20\d{2})\s*年\s*第?\s*([1-4一二三四])\s*季度")
        consume(quarter, quarter_builder)

        year = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
        consume(
            year,
            lambda m: _Filter(
                sql=f"strftime('%Y', o.created_at) = '{m.group(1)}'",
                requires=_TIME_REQUIRES,
                description=f"{m.group(1)}年",
                kind="time",
            ),
        )

        recent_days = re.compile(r"最近\s*(\d+)\s*天")
        consume(
            recent_days,
            lambda m: _Filter(
                sql=f"o.created_at >= datetime('now', '-{int(m.group(1))} days')",
                requires=_TIME_REQUIRES,
                description=f"最近{m.group(1)}天",
                kind="time",
            ),
        )

        city_pattern = re.compile("|".join(re.escape(city) for city in _CITIES))
        consume(
            city_pattern,
            lambda m: _Filter(
                sql=f"u.city = '{m.group(0)}'",
                requires=["users"],
                description=f"城市={m.group(0)}",
                kind="city",
            ),
        )

        region_pattern = re.compile(
            f"({'|'.join(re.escape(region) for region in _REGIONS)})\\s*(?:地区|区域|大区)?"
        )
        consume(
            region_pattern,
            lambda m: _Filter(
                sql=f"u.region = '{m.group(1)}'",
                requires=["users"],
                description=f"地区={m.group(1)}",
                kind="region",
                value=m.group(1),
            ),
        )

        category_pattern = re.compile(
            f"({'|'.join(re.escape(category) for category in _CATEGORIES)})\\s*(?:品类|类目)?"
        )
        consume(
            category_pattern,
            lambda m: _Filter(
                sql=f"p.category = '{m.group(1)}'",
                requires=["products"],
                description=f"品类={m.group(1)}",
                kind="category",
                value=m.group(1),
            ),
        )

        status_pattern = re.compile("|".join(re.escape(word) for word in _STATUS_WORDS))

        def status_builder(match: re.Match[str]) -> _Filter:
            nonlocal status_explicit
            status_explicit = True
            status = _STATUS_WORDS[match.group(0)]
            return _Filter(
                sql=f"o.status = '{status}'",
                requires=_TIME_REQUIRES,
                description=f"订单状态={status}",
                kind="status",
            )

        consume(status_pattern, status_builder)
        return filters, masked, status_explicit

    # --------------------------------------------------------------- SQL 构建
    def _build_metric_sql(self, plan: _Plan) -> str:
        metric = plan.metric
        assert metric is not None and metric.expression
        base = metric.base_table
        required = list(metric.requires)
        for dimension in plan.dimensions:
            required.extend(dimension.requires)
        order_level = base == "orders" and "order_items" not in metric.requires
        where_parts: list[str] = []
        if metric.filter and not plan.skip_metric_filter:
            where_parts.append(metric.filter)
        for item in plan.filters:
            if item.kind == "category" and order_level:
                where_parts.append(self._category_exists(item.value, "o.id"))
                continue
            required.extend(item.requires)
            if item.sql not in where_parts:
                where_parts.append(item.sql)

        select_parts: list[str] = []
        group_parts: list[str] = []
        for dimension in plan.dimensions:
            select_parts.append(f"{dimension.expression} AS {dimension.name}")
            group_parts.append(str(len(select_parts)))
        select_parts.append(f"{metric.expression} AS {metric.name}")

        lines = [
            f"SELECT {', '.join(select_parts)}",
            f"FROM {self._from_clause(base, required)}",
        ]
        if where_parts:
            lines.append(f"WHERE {' AND '.join(where_parts)}")
        if group_parts:
            lines.append(f"GROUP BY {', '.join(group_parts)}")
        if plan.top_n and plan.dimensions:
            direction = "DESC" if plan.descending else "ASC"
            lines.append(f"ORDER BY {metric.name} {direction}")
        elif plan.dimensions:
            time_ordinals = [
                str(index + 1)
                for index, dimension in enumerate(plan.dimensions)
                if dimension.name in _TIME_DIMENSIONS
            ]
            if time_ordinals:
                lines.append(f"ORDER BY {', '.join(time_ordinals)} ASC")
            else:
                lines.append(f"ORDER BY {metric.name} DESC")
        limit = plan.top_n if plan.top_n else self.max_rows
        lines.append(f"LIMIT {min(limit, self.max_rows)}")
        return "\n".join(lines)

    def _build_detail_sql(self, plan: _Plan) -> str:
        table = plan.detail_table
        assert table is not None
        alias = _ALIASES[table]
        order_ref = {"orders": "o.id", "refunds": "r.order_id"}.get(table)
        required: list[str] = []
        where_parts: list[str] = []
        for item in plan.filters:
            if item.kind == "category" and order_ref is not None:
                where_parts.append(self._category_exists(item.value, order_ref))
                continue
            required.extend(item.requires)
            where_parts.append(item.sql)
        from_clause = self._from_clause(table, required)
        columns = ", ".join(
            f"{expression} AS {column_alias}"
            for expression, column_alias in _DETAIL_COLUMNS[table]
        )
        lines = [f"SELECT {columns}", f"FROM {from_clause}"]
        if where_parts:
            lines.append(f"WHERE {' AND '.join(where_parts)}")
        if table == "order_items":
            lines.append(f"ORDER BY {alias}.id DESC")
        else:
            lines.append(f"ORDER BY {alias}.created_at DESC, {alias}.id DESC")
        lines.append(f"LIMIT {plan.detail_limit}")
        return "\n".join(lines)

    @staticmethod
    def _category_exists(category: str, order_reference: str) -> str:
        return (
            f"{order_reference} IN (SELECT oi_f.order_id FROM order_items oi_f "
            f"JOIN products p_f ON p_f.id = oi_f.product_id "
            f"WHERE p_f.category = '{category}')"
        )

    def _from_clause(self, base_table: str, required_tables: list[str]) -> str:
        clauses = [f"{base_table} {_ALIASES[base_table]}"]
        joined = {base_table}
        for target in self._dedupe(required_tables):
            if target in joined or target not in self.semantic.tables:
                continue
            for relation in self.semantic.join_path(base_table, target):
                from_table, to_table = relation.from_table, relation.to_table
                join_type = relation.join_type.upper()
                if from_table in joined and to_table not in joined:
                    clauses.append(
                        f"{join_type} JOIN {to_table} {_ALIASES[to_table]} "
                        f"ON {_ALIASES[to_table]}.{relation.to_column} = "
                        f"{_ALIASES[from_table]}.{relation.from_column}"
                    )
                    joined.add(to_table)
                elif to_table in joined and from_table not in joined:
                    clauses.append(
                        f"{join_type} JOIN {from_table} {_ALIASES[from_table]} "
                        f"ON {_ALIASES[from_table]}.{relation.from_column} = "
                        f"{_ALIASES[to_table]}.{relation.to_column}"
                    )
                    joined.add(from_table)
        return "\n".join(clauses)

    @staticmethod
    def _dedupe(items: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in items:
            if item not in seen:
                seen.add(item)
                result.append(item)
        return result

    # ------------------------------------------------------------- 表达层
    def _title(self, plan: _Plan) -> str:
        metric = plan.metric
        assert metric is not None
        if not plan.dimensions:
            return f"整体{metric.label}"
        labels = "、".join(dimension.label for dimension in plan.dimensions)
        if plan.top_n:
            prefix = "" if plan.descending else "最低 "
            return f"{metric.label}{prefix} Top{plan.top_n} {labels}"
        if len(plan.dimensions) == 1 and plan.dimensions[0].name in _TIME_DIMENSIONS:
            return f"{metric.label}{plan.dimensions[0].label}趋势"
        return f"各{labels}的{metric.label}"

    def _chart(self, plan: _Plan, question: str) -> dict[str, Any] | None:
        metric = plan.metric
        assert metric is not None
        if not plan.dimensions or len(plan.dimensions) > 1:
            return None
        time_dims = [item for item in plan.dimensions if item.name in _TIME_DIMENSIONS]
        if time_dims:
            return {
                "type": "line",
                "x": time_dims[0].name,
                "y": [metric.name],
            }
        if any(hint in question for hint in _SHARE_WORDS) and len(plan.dimensions) == 1:
            return {
                "type": "pie",
                "x": plan.dimensions[0].name,
                "y": [metric.name],
            }
        return {"type": "bar", "x": plan.dimensions[0].name, "y": [metric.name]}

    def _explanation(self, plan: _Plan) -> str:
        metric = plan.metric
        assert metric is not None
        if plan.fallback_note:
            parts = [plan.fallback_note.rstrip("。")]
            if plan.filters:
                descriptions = "、".join(item.description for item in plan.filters)
                parts.append(f"筛选条件：{descriptions}")
            return "；".join(parts) + "。"
        parts = []
        if plan.dimensions:
            labels = "、".join(dimension.label for dimension in plan.dimensions)
            parts.append(f"按{labels}分组统计{metric.label}")
        else:
            parts.append(f"计算整体{metric.label}")
        if metric.filter:
            parts.append("仅统计已支付订单")
        if plan.filters:
            descriptions = "、".join(item.description for item in plan.filters)
            parts.append(f"筛选条件：{descriptions}")
        if plan.top_n:
            parts.append(f"按{metric.label}{'降序' if plan.descending else '升序'}取前 {plan.top_n}")
        return "；".join(parts) + "。"

    # ---------------------------------------------------------------- 安全
    @staticmethod
    def _danger_sql(question: str) -> str | None:
        looks_like_raw_sql = bool(
            _SQL_START_RE.search(question) and re.search(r"(?i)\b(from|join|into|table)\b", question)
        )
        if not _DANGER_RE.search(question) and not looks_like_raw_sql:
            return None
        if "sqlite_master" in question or "sqlite_schema" in question:
            return "SELECT * FROM sqlite_master LIMIT 10"
        start = _SQL_START_RE.search(question)
        if start is None:
            return question.strip()
        fragment = "".join(
            char for char in question[start.start() :] if char in _SQL_ALLOWED_CHARS
        ).strip()
        return fragment or question.strip()

    # ---------------------------------------------------------------- 总结
    def _summarize(self, messages: list[dict[str, str]]) -> str:
        payload: dict[str, Any] = {}
        for message in messages:
            content = message.get("content", "")
            marker = content.find("RESULT_JSON:")
            if marker < 0:
                continue
            raw = content[marker + len("RESULT_JSON:") :].strip()
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {}
            break
        if not payload:
            return "查询已完成，但暂时无法生成结果摘要。"

        question = str(payload.get("question", ""))
        columns: list[dict[str, Any]] = payload.get("columns") or []
        rows: list[list[Any]] = payload.get("rows_preview") or []
        row_count = int(payload.get("row_count") or len(rows))
        metric = payload.get("metric") or {}
        unit = str(metric.get("unit") or "")
        number_format = str(metric.get("format") or "number")
        label = str(metric.get("label") or "")

        if not rows:
            return "没有查询到符合条件的数据，可以尝试放宽时间范围或筛选条件。"

        if len(rows) == 1:
            pieces: list[str] = []
            for index, column in enumerate(columns):
                if column.get("type") != "number":
                    continue
                value = rows[0][index] if index < len(rows[0]) else None
                pieces.append(
                    f"{column.get('name', '')} = {_format_value(value, number_format, unit)}"
                )
            if pieces:
                return f"「{question}」的结果：{'；'.join(pieces)}。"
            return f"「{question}」共返回 1 行结果。"

        numeric_indexes = [
            index for index, column in enumerate(columns) if column.get("type") == "number"
        ]
        if not label and len(numeric_indexes) != 1:
            return f"共返回 {row_count} 行数据，可在下方表格查看明细。"
        dimension_index = next(
            (
                index
                for index, column in enumerate(columns)
                if column.get("type") != "number"
            ),
            None,
        )
        summary = f"共返回 {row_count} 行数据。"
        if numeric_indexes and dimension_index is not None:
            value_index = numeric_indexes[0]
            pairs = [
                (row[dimension_index], row[value_index])
                for row in rows
                if len(row) > value_index
                and isinstance(row[value_index], (int, float))
                and len(row) > dimension_index
            ]
            if pairs:
                top_dimension, top_value = max(pairs, key=lambda item: item[1])
                low_dimension, low_value = min(pairs, key=lambda item: item[1])
                metric_label = label or columns[value_index].get("name", "指标")
                summary += (
                    f"{columns[dimension_index].get('name', '分组')}={top_dimension} 的"
                    f"{metric_label}最高，为 {_format_value(top_value, number_format, unit)}；"
                    f"{low_dimension} 最低，为 {_format_value(low_value, number_format, unit)}。"
                )
        return summary


def _format_value(value: Any, number_format: str, unit: str) -> str:
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (int, float)):
        if number_format == "percent":
            return f"{value * 100:.2f}%"
        if float(value).is_integer():
            return f"{int(value):,}{unit}"
        return f"{value:,.2f}{unit}"
    return f"{value}{unit}" if value is not None else "空"