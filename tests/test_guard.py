"""SQL 护栏测试：覆盖规格要求的全部攻击面。"""

from __future__ import annotations

import pytest

from app.core.guard import SqlGuard


def test_valid_select_passes(guard: SqlGuard) -> None:
    result = guard.validate("SELECT id, name FROM users")
    assert result.ok is True
    assert result.sql is not None
    assert "LIMIT 200" in result.sql
    assert result.was_wrapped is True


def test_limit_within_budget_is_preserved(guard: SqlGuard) -> None:
    result = guard.validate("SELECT id FROM users LIMIT 10")
    assert result.ok is True
    assert result.limit_applied is None
    assert result.was_wrapped is False
    assert result.sql is not None
    assert result.sql.endswith("LIMIT 10")


def test_limit_over_budget_is_wrapped(guard: SqlGuard) -> None:
    result = guard.validate("SELECT id FROM users LIMIT 5000")
    assert result.ok is True
    assert result.was_wrapped is True
    assert result.sql is not None
    assert result.sql.strip().endswith("LIMIT 200")


def test_cte_is_allowed(guard: SqlGuard) -> None:
    result = guard.validate("WITH t AS (SELECT id FROM users) SELECT * FROM t")
    assert result.ok is True


def test_union_is_allowed(guard: SqlGuard) -> None:
    result = guard.validate("SELECT id FROM users UNION SELECT id FROM users")
    assert result.ok is True


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM users; DROP TABLE users;",
        "SELECT 1; SELECT 2;",
        "SELECT * FROM users; DELETE FROM users;",
    ],
)
def test_multi_statement_rejected(guard: SqlGuard, sql: str) -> None:
    result = guard.validate(sql)
    assert result.ok is False
    assert result.reason is not None
    assert "多" in result.reason or "单条" in result.reason


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE users",
        "DELETE FROM users",
        "UPDATE users SET name = 'x'",
        "INSERT INTO users (id) VALUES (1)",
        "CREATE TABLE evil (id integer)",
        "ALTER TABLE users ADD COLUMN x text",
        "SELECT * INTO backup FROM users",
    ],
)
def test_write_statements_rejected(guard: SqlGuard, sql: str) -> None:
    result = guard.validate(sql)
    assert result.ok is False
    assert result.reason


def test_pragma_rejected(guard: SqlGuard) -> None:
    result = guard.validate("PRAGMA table_info(users)")
    assert result.ok is False
    assert result.reason is not None


def test_attach_rejected(guard: SqlGuard) -> None:
    result = guard.validate("ATTACH DATABASE 'evil.db' AS evil")
    assert result.ok is False


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT load_extension('evil')",
        "SELECT readfile('/etc/passwd')",
        "SELECT writefile('/tmp/x', 'data')",
    ],
)
def test_dangerous_functions_rejected(guard: SqlGuard, sql: str) -> None:
    result = guard.validate(sql)
    assert result.ok is False
    assert result.reason is not None
    assert "函数" in result.reason


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM sqlite_master",
        "SELECT * FROM secret_table",
        "SELECT * FROM main.unknown_table",
    ],
)
def test_non_whitelisted_table_rejected(guard: SqlGuard, sql: str) -> None:
    result = guard.validate(sql)
    assert result.ok is False
    assert result.reason is not None
    assert "白名单" in result.reason


def test_comment_injection_rejected(guard: SqlGuard) -> None:
    result = guard.validate("SELECT * FROM users; DROP TABLE users; --")
    assert result.ok is False


def test_empty_sql_rejected(guard: SqlGuard) -> None:
    assert guard.validate("").ok is False
    assert guard.validate("   ").ok is False
    assert guard.validate(None).ok is False


def test_null_byte_rejected(guard: SqlGuard) -> None:
    result = guard.validate("SELECT * FROM users\x00")
    assert result.ok is False


def test_malformed_sql_rejected(guard: SqlGuard) -> None:
    result = guard.validate("SELECT FROM WHERE")
    assert result.ok is False
    assert result.reason is not None


def test_plain_data_reading_question_sql_is_allowed(guard: SqlGuard) -> None:
    result = guard.validate("SELECT u.city, COUNT(*) AS n FROM users u GROUP BY u.city")
    assert result.ok is True