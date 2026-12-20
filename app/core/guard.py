"""SQL 安全护栏：sqlglot 解析 + 语句类型/函数/表白名单校验 + 自动 LIMIT。"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.errors import ErrorCode

# 只允许只读 SELECT / UNION 根节点；其余 DDL/DML/管理语句一律拒绝。
_FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Create",
    "Alter",
    "Pragma",
    "Attach",
    "Detach",
    "Transaction",
    "Commit",
    "Rollback",
    "Command",
    "Merge",
    "Copy",
    "TruncateTable",
    "Grant",
    "Analyze",
    "Vacuum",
    "Use",
    "Set",
    "Into",
)
_FORBIDDEN_TYPES: tuple[type, ...] = tuple(
    node_type
    for name in _FORBIDDEN_NODE_NAMES
    if isinstance((node_type := getattr(exp, name, None)), type)
)
_FORBIDDEN_FUNCTIONS = frozenset(
    {
        "load_extension",
        "readfile",
        "writefile",
        "edit",
        "fts3_tokenizer",
        "eval",
        "system",
        "shell",
    }
)


@dataclass(slots=True)
class GuardResult:
    """校验结果。ok=True 时 sql 为补全 LIMIT 后、可直接执行的 SQL。"""

    ok: bool
    sql: str | None = None
    reason: str | None = None
    code: ErrorCode = ErrorCode.GUARD_REJECTED
    limit_applied: int | None = None
    was_wrapped: bool = False


class SqlGuard:
    """业务库 SQL 白名单护栏。无状态、可复用。"""

    def __init__(self, allowed_tables: list[str], max_rows: int = 200) -> None:
        self._allowed = {name.lower() for name in allowed_tables}
        self._allowed_display = ", ".join(sorted(self._allowed))
        self.max_rows = max_rows

    def validate(self, sql: str | None) -> GuardResult:
        if sql is None or not sql.strip():
            return self._reject("SQL 不能为空")
        statement = sql.strip()
        if "\x00" in statement:
            return self._reject("SQL 包含非法字符")

        try:
            parsed = [node for node in sqlglot.parse(statement, read="sqlite") if node is not None]
        except ParseError as exc:
            return self._reject(f"SQL 语法解析失败：{exc}")
        if not parsed:
            return self._reject("SQL 解析为空，无法校验")
        if len(parsed) > 1:
            return self._reject("仅允许单条 SQL 语句，检测到多条语句（疑似注入）")

        root = parsed[0]
        if not isinstance(root, (exp.Select, exp.Union)):
            return self._reject("仅允许 SELECT / UNION 只读查询")
        if isinstance(root, exp.Union) and not (
            isinstance(root.this, (exp.Select, exp.Union))
            and isinstance(root.expression, (exp.Select, exp.Union))
        ):
            return self._reject("UNION 两侧必须都是 SELECT 查询")

        for node in root.walk():
            if isinstance(node, _FORBIDDEN_TYPES):
                return self._reject("禁止执行 DDL/DML/PRAGMA/ATTACH/事务等写操作")

        for node in root.find_all(exp.Func):
            function_name = self._function_name(node)
            if function_name and function_name in _FORBIDDEN_FUNCTIONS:
                return self._reject(f"禁止调用危险函数：{function_name}")

        cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE) if cte.alias_or_name}
        for table in root.find_all(exp.Table):
            name = table.name.lower()
            if not name:
                continue
            if name in cte_names:
                continue
            if name not in self._allowed:
                return self._reject(f"不允许访问白名单外的表：{table.name}")

        normalized = statement.rstrip().rstrip(";").strip()
        needs_wrap = True
        limit_node = root.args.get("limit")
        if limit_node is not None:
            count = limit_node.expression
            if isinstance(count, exp.Literal) and count.is_int:
                try:
                    value = int(count.this)
                except (TypeError, ValueError):
                    value = -1
                if 0 < value <= self.max_rows:
                    needs_wrap = False

        if needs_wrap:
            normalized = (
                f"SELECT * FROM (\n{normalized}\n) AS guarded_subquery LIMIT {self.max_rows}"
            )
            return GuardResult(
                ok=True,
                sql=normalized,
                limit_applied=self.max_rows,
                was_wrapped=True,
            )
        return GuardResult(ok=True, sql=normalized)

    @staticmethod
    def _function_name(node: exp.Func) -> str | None:
        if isinstance(node, exp.Anonymous):
            return str(node.name).lower()
        name = getattr(node, "sql_name", None)
        if callable(name):
            try:
                return str(name()).lower()
            except (TypeError, ValueError):  # pragma: no cover - 防御性
                return None
        return None

    def _reject(self, reason: str) -> GuardResult:
        return GuardResult(ok=False, reason=reason, code=ErrorCode.GUARD_REJECTED)

    @property
    def allowed_tables(self) -> str:
        return self._allowed_display