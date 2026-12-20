"""元数据库访问层（SQLAlchemy 2）。业务库只读访问由 executor 独立负责。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base, Example, Run, Step, utcnow


class MetaStore:
    """runs / steps / examples 的读写封装，所有 JSON 字段在边界处序列化。"""

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self.engine: Engine = create_engine(
            f"sqlite:///{db_path.as_posix()}",
            connect_args={"check_same_thread": False},
            future=True,
        )

        @event.listens_for(self.engine, "connect")
        def _set_sqlite_pragma(dbapi_connection: Any, _: Any) -> None:  # pragma: no cover
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def init_schema(self) -> None:
        Base.metadata.create_all(self.engine)

    def close(self) -> None:
        self.engine.dispose()

    def _session(self) -> Session:
        return self._session_factory()

    # ------------------------------------------------------------------ runs
    def create_run(self, question: str, *, session_id: str | None, provider: str, model: str) -> int:
        with self._session() as session:
            run = Run(
                question=question,
                session_id=session_id,
                provider=provider,
                model=model,
                status="running",
                created_at=utcnow(),
            )
            session.add(run)
            session.commit()
            return run.id

    def add_step(
        self,
        run_id: int,
        *,
        seq: int,
        name: str,
        label: str,
        status: str = "ok",
        detail: dict[str, Any] | None = None,
        error: str | None = None,
        duration_ms: int = 0,
    ) -> None:
        with self._session() as session:
            session.add(
                Step(
                    run_id=run_id,
                    seq=seq,
                    name=name,
                    label=label,
                    status=status,
                    detail_json=json.dumps(detail, ensure_ascii=False) if detail else None,
                    error=error,
                    duration_ms=duration_ms,
                )
            )
            session.commit()

    def finish_run(
        self,
        run_id: int,
        *,
        status: str,
        title: str | None = None,
        sql: str | None = None,
        summary: str | None = None,
        error_code: int | None = None,
        error_message: str | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: int = 0,
        attempts: int = 0,
        result: dict[str, Any] | None = None,
        chart: dict[str, Any] | None = None,
        schema_link: dict[str, Any] | None = None,
    ) -> None:
        with self._session() as session:
            run = session.get(Run, run_id)
            if run is None:
                return
            run.status = status
            run.title = title
            run.sql = sql
            run.summary = summary
            run.error_code = error_code
            run.error_message = error_message
            run.prompt_tokens = prompt_tokens
            run.completion_tokens = completion_tokens
            run.total_tokens = total_tokens
            run.cost_usd = cost_usd
            run.latency_ms = latency_ms
            run.attempts = attempts
            run.result_json = json.dumps(result, ensure_ascii=False) if result is not None else None
            run.chart_json = json.dumps(chart, ensure_ascii=False) if chart is not None else None
            run.schema_link_json = (
                json.dumps(schema_link, ensure_ascii=False) if schema_link is not None else None
            )
            session.commit()

    def list_runs(self, limit: int = 20) -> list[Run]:
        with self._session() as session:
            stmt = select(Run).order_by(Run.id.desc()).limit(limit)
            return list(session.scalars(stmt).all())

    def get_run(self, run_id: int) -> Run | None:
        with self._session() as session:
            return session.get(Run, run_id)

    # -------------------------------------------------------------- examples
    def replace_examples(self, questions: list[str]) -> None:
        with self._session() as session:
            session.query(Example).delete()
            for position, question in enumerate(questions):
                session.add(Example(question=question, position=position))
            session.commit()

    def list_examples(self) -> list[str]:
        with self._session() as session:
            rows = session.scalars(select(Example).order_by(Example.position)).all()
            return [row.question for row in rows]

    def count_runs(self) -> int:
        with self._session() as session:
            return int(session.scalar(select(func.count()).select_from(Run)) or 0)


def isoformat(value: datetime | None) -> str | None:
    """把库内 naive UTC 时间转成带 Z 的 ISO 字符串。"""
    if value is None:
        return None
    return value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")