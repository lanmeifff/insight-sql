"""只读执行器：SQLite URI mode=ro + progress handler 超时 + 行数上限。"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.errors import ErrorCode


class ExecutionError(RuntimeError):
    """执行失败 / 超时。message 已脱敏，可直接展示给用户。"""

    def __init__(self, message: str, *, code: ErrorCode = ErrorCode.EXECUTION_FAILED) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(slots=True)
class ExecutionResult:
    columns: list[dict[str, str]] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    elapsed_ms: int = 0


class SqlExecutor:
    """每次执行使用独立只读连接，避免连接状态泄漏。"""

    def __init__(self, db_path: Path, *, max_rows: int = 200, timeout_seconds: float = 3.0) -> None:
        self.db_path = db_path
        self.max_rows = max_rows
        self.timeout_seconds = timeout_seconds

    def _connect(self) -> sqlite3.Connection:
        if not self.db_path.exists():
            raise ExecutionError(
                "业务数据库不存在，请先运行 `python scripts/seed_demo.py` 生成演示数据",
                code=ErrorCode.EXECUTION_FAILED,
            )
        uri = f"file:{quote(self.db_path.as_posix(), safe='/:')}?mode=ro"
        try:
            return sqlite3.connect(uri, uri=True, timeout=2.0)
        except sqlite3.Error as exc:  # pragma: no cover - 极端环境
            raise ExecutionError(f"无法以只读方式打开数据库：{exc}") from exc

    def execute(self, sql: str) -> ExecutionResult:
        started = time.monotonic()
        connection = self._connect()
        timed_out = False

        def progress_handler() -> int:
            nonlocal timed_out
            if time.monotonic() - started > self.timeout_seconds:
                timed_out = True
                return 1
            return 0

        connection.set_progress_handler(progress_handler, 1_000)
        try:
            cursor = connection.execute(sql)
            fetched = cursor.fetchmany(self.max_rows + 1)
            columns = self._columns(cursor.description or [], fetched)
            truncated = len(fetched) > self.max_rows
            rows = [self._normalize_row(row) for row in fetched[: self.max_rows]]
        except sqlite3.OperationalError as exc:
            if timed_out or "interrupted" in str(exc).lower():
                raise ExecutionError(
                    f"查询超时（>{self.timeout_seconds:g}s），请缩小时间范围或减少聚合数据量",
                    code=ErrorCode.QUERY_TIMEOUT,
                ) from exc
            raise ExecutionError(self._sanitize(str(exc))) from exc
        except sqlite3.DatabaseError as exc:
            raise ExecutionError(self._sanitize(str(exc))) from exc
        finally:
            connection.set_progress_handler(None, 0)
            connection.close()

        return ExecutionResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    @staticmethod
    def _sanitize(message: str) -> str:
        cleaned = " ".join(message.split())
        if len(cleaned) > 300:
            cleaned = cleaned[:300] + "…"
        return cleaned or "SQL 执行失败"

    @staticmethod
    def _columns(
        description: list[tuple[Any, ...]],
        rows: list[tuple[Any, ...]],
    ) -> list[dict[str, str]]:
        columns: list[dict[str, str]] = []
        for index, meta in enumerate(description):
            name = str(meta[0])
            columns.append({"name": name, "type": SqlExecutor._infer_type(rows, index)})
        return columns

    @staticmethod
    def _infer_type(rows: list[tuple[Any, ...]], index: int) -> str:
        for row in rows:
            value = row[index] if index < len(row) else None
            if value is None:
                continue
            if isinstance(value, bool):
                return "number"
            if isinstance(value, (int, float)):
                return "number"
            if isinstance(value, bytes):
                return "blob"
            return "string"
        return "null"

    @staticmethod
    def _normalize_row(row: tuple[Any, ...]) -> list[Any]:
        normalized: list[Any] = []
        for value in row:
            if isinstance(value, bool):
                normalized.append(int(value))
            elif isinstance(value, bytes):
                normalized.append(value.hex())
            elif isinstance(value, (int, float, str)) or value is None:
                normalized.append(value)
            else:  # pragma: no cover - sqlite3 默认类型之外
                normalized.append(str(value))
        return normalized