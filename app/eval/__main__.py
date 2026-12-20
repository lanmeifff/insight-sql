"""评测 CLI：python -m app.eval --dataset evals/golden.jsonl --provider mock。

退出码：0 达标；1 未达标或数据集错误；2 缺少业务库等前置条件。
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.config import get_settings
from app.eval.metrics import dumps_report
from app.eval.runner import EvalReport, GoldenDatasetError, run_eval

ROOT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = ROOT_DIR / "evals" / "golden.jsonl"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "reports"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.eval",
        description="对 golden set 运行离线评测，输出结果集准确率与 token 统计",
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="golden JSONL 路径")
    parser.add_argument(
        "--provider",
        choices=["mock", "openai"],
        default=None,
        help="覆盖 LLM provider（默认读取 INSIGHTSQL_LLM_PROVIDER，即 mock）",
    )
    parser.add_argument("--model", default=None, help="覆盖模型名（provider=openai 时使用）")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 条（CI smoke 用）")
    parser.add_argument(
        "--min-exec-accuracy",
        type=float,
        default=0.0,
        help="execution accuracy 阈值，低于该值 exit 1",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="JSON 报告输出目录（该目录已 gitignore）",
    )
    return parser


def _print_report(report: EvalReport) -> None:
    print()
    print(
        f"{'id':<26}{'valid':<7}{'match':<7}{'latency':>9}{'tokens':>9}"
    )
    print("-" * 62)
    for outcome in report.outcomes:
        valid = "PASS" if outcome.valid_sql else "FAIL"
        match = "PASS" if outcome.execution_match else "FAIL"
        print(
            f"{outcome.id:<26}{valid:<7}{match:<7}"
            f"{outcome.latency_ms:>7}ms{outcome.tokens:>9}"
        )
        if outcome.error:
            print(f"  └─ {outcome.error}")
    summary = report.summary
    print("-" * 62)
    print(f"dataset              : {report.dataset}")
    print(f"provider / model     : {report.provider} / {report.model}")
    print(f"samples              : {summary.total}")
    print(f"valid SQL rate       : {summary.valid_sql_rate:.2%}")
    print(f"execution accuracy   : {summary.execution_accuracy:.2%}")
    print(f"avg latency          : {summary.avg_latency_ms:.1f} ms")
    print(f"avg tokens / sample  : {summary.avg_tokens:.0f}")
    print(
        "schema linking tokens: "
        f"{summary.linked_tokens} / {summary.full_tokens} "
        f"(saved {summary.schema_linking_saved_percent:.1f}%)"
    )


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = get_settings()
    if not settings.business_db_path.exists():
        print(
            f"[eval] 业务库不存在：{settings.business_db_path}\n"
            "[eval] 请先运行：python scripts/seed_demo.py",
            file=sys.stderr,
        )
        return 2
    try:
        report = run_eval(
            args.dataset,
            provider=args.provider,
            model=args.model,
            limit=args.limit,
            settings=settings,
        )
    except GoldenDatasetError as exc:
        print(f"[eval] 数据集错误：{exc}", file=sys.stderr)
        return 1

    _print_report(report)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.output_dir / f"eval-{timestamp}.json"
    report_path.write_text(dumps_report(report.to_dict()), encoding="utf-8")
    print(f"report               : {report_path}")

    if report.summary.total == 0:
        print("[eval] 没有可评测样本", file=sys.stderr)
        return 1
    if report.summary.execution_accuracy < args.min_exec_accuracy:
        print(
            f"[eval] execution accuracy {report.summary.execution_accuracy:.2%} "
            f"低于阈值 {args.min_exec_accuracy:.2%}",
            file=sys.stderr,
        )
        return 1
    print("[eval] 达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())