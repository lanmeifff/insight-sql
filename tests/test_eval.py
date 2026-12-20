"""评测模块测试：结果集比较、golden 数据集与 CLI 退出码。"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

from app.config import Settings
from app.core.executor import SqlExecutor
from app.core.guard import SqlGuard
from app.eval.metrics import CaseOutcome, results_match, summarize
from app.eval.runner import load_golden, run_eval

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = REPO_ROOT / "evals" / "golden.jsonl"


def test_results_match_ignores_row_order() -> None:
    expected = [["a", 1], ["b", 2]]
    actual = [["b", 2], ["a", 1]]
    assert results_match(expected, actual) is True


def test_results_match_tolerates_float_noise() -> None:
    assert results_match([[0.30000000000000004]], [[0.3]]) is True
    assert results_match([[1.0]], [[1.01]]) is False


def test_results_match_detects_shape_mismatch() -> None:
    assert results_match([[1]], [[1], [2]]) is False
    assert results_match([[1, 2]], [[1]]) is False
    assert results_match([], []) is True


def test_summarize_computes_rates() -> None:
    outcomes = [
        CaseOutcome("a", "q1", valid_sql=True, execution_match=True, latency_ms=10, tokens=100),
        CaseOutcome("b", "q2", valid_sql=True, execution_match=False, latency_ms=20, tokens=200),
        CaseOutcome("c", "q3", valid_sql=False, execution_match=False, latency_ms=30, tokens=0),
    ]
    summary = summarize(outcomes)
    assert summary.total == 3
    assert summary.valid_sql_rate == 2 / 3
    assert summary.execution_accuracy == 1 / 3
    assert summary.avg_latency_ms == 20
    assert summary.avg_tokens == 100


def test_golden_dataset_is_large_and_unique() -> None:
    cases = load_golden(GOLDEN_PATH)
    assert len(cases) >= 24
    assert len({case.id for case in cases}) == len(cases)
    assert all(case.question and case.expected_sql for case in cases)


def test_golden_expected_sql_is_safe_and_executable(
    executor: SqlExecutor, guard: SqlGuard
) -> None:
    for case in load_golden(GOLDEN_PATH):
        guarded = guard.validate(case.expected_sql)
        assert guarded.ok is True, f"{case.id}: {guarded.reason}"
        assert guarded.sql is not None
        result = executor.execute(guarded.sql)
        assert result.columns, case.id


def test_run_eval_against_small_database(settings: Settings) -> None:
    report = run_eval(GOLDEN_PATH, limit=3, settings=settings)
    assert report.summary.total == 3
    assert report.summary.valid_sql_rate == 1.0
    assert report.summary.execution_accuracy == 1.0
    assert report.summary.schema_linking_saved_percent > 0
    payload = report.to_dict()
    json.dumps(payload, ensure_ascii=False)
    assert payload["provider"] == "mock"


def test_cli_returns_zero_when_threshold_met(
    settings: Settings, tmp_path: Path, monkeypatch, capsys
) -> None:
    cli = importlib.import_module("app.eval.__main__")
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    code = cli.main(
        [
            "--dataset",
            str(GOLDEN_PATH),
            "--limit",
            "2",
            "--min-exec-accuracy",
            "0.5",
            "--output-dir",
            str(tmp_path),
        ]
    )
    capsys.readouterr()
    assert code == 0
    assert list(tmp_path.glob("eval-*.json"))


def test_cli_returns_one_when_threshold_missed(
    settings: Settings, tmp_path: Path, monkeypatch, capsys
) -> None:
    cli = importlib.import_module("app.eval.__main__")
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    code = cli.main(
        [
            "--dataset",
            str(GOLDEN_PATH),
            "--limit",
            "2",
            "--min-exec-accuracy",
            "1.1",
            "--output-dir",
            str(tmp_path),
        ]
    )
    capsys.readouterr()
    assert code == 1


def test_cli_returns_one_for_missing_dataset(
    settings: Settings, tmp_path: Path, monkeypatch, capsys
) -> None:
    cli = importlib.import_module("app.eval.__main__")
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    code = cli.main(
        ["--dataset", str(tmp_path / "missing.jsonl"), "--output-dir", str(tmp_path)]
    )
    capsys.readouterr()
    assert code == 1


def test_cli_returns_two_without_business_database(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    cli = importlib.import_module("app.eval.__main__")
    missing_settings = Settings(
        business_db_path=tmp_path / "missing.db",
        meta_db_path=tmp_path / "meta.db",
        semantic_config_path=REPO_ROOT / "config" / "semantic.yml",
    )
    monkeypatch.setattr(cli, "get_settings", lambda: missing_settings)
    code = cli.main(["--dataset", str(GOLDEN_PATH)])
    capsys.readouterr()
    assert code == 2