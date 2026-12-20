"""只读执行器测试：结果结构、只读保护、超时与行数上限。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.executor import ExecutionError, SqlExecutor
from app.errors import ErrorCode


def test_execute_returns_structured_result(executor: SqlExecutor) -> None:
    result = executor.execute("SELECT id, name, age FROM users ORDER BY id LIMIT 5")
    assert len(result.rows) == 5
    assert result.row_count == 5
    assert result.truncated is False
    assert [column["name"] for column in result.columns] == ["id", "name", "age"]
    assert result.columns[0]["type"] == "number"
    assert result.columns[1]["type"] == "string"
    assert result.elapsed_ms >= 0


def test_execute_truncates_at_max_rows(settings) -> None:
    limited = SqlExecutor(
        settings.business_db_path, max_rows=10, timeout_seconds=2.0
    )
    result = limited.execute("SELECT id FROM orders ORDER BY id LIMIT 500")
    assert result.row_count == 10
    assert result.truncated is True


def test_execute_is_read_only(executor: SqlExecutor) -> None:
    with pytest.raises(ExecutionError) as excinfo:
        executor.execute("DELETE FROM users")
    assert "readonly" in excinfo.value.message.lower() or "只读" in excinfo.value.message


def test_execute_timeout(settings) -> None:
    fast_timeout = SqlExecutor(settings.business_db_path, max_rows=200, timeout_seconds=0.05)
    with pytest.raises(ExecutionError) as excinfo:
        fast_timeout.execute(
            "WITH RECURSIVE cnt(x) AS ("
            "SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 50000000"
            ") SELECT count(*) FROM cnt"
        )
    assert excinfo.value.code == ErrorCode.QUERY_TIMEOUT
    assert "超时" in excinfo.value.message


def test_missing_database_raises_readable_error(tmp_path: Path) -> None:
    executor = SqlExecutor(tmp_path / "missing.db")
    with pytest.raises(ExecutionError) as excinfo:
        executor.execute("SELECT 1")
    assert "seed_demo" in excinfo.value.message


def test_normalizes_rows(executor: SqlExecutor) -> None:
    result = executor.execute(
        "SELECT o.id, o.status, o.total_amount FROM orders o ORDER BY o.id LIMIT 3"
    )
    for row in result.rows:
        assert len(row) == 3
        assert isinstance(row[0], int)
        assert isinstance(row[1], str)
        assert isinstance(row[2], (int, float))