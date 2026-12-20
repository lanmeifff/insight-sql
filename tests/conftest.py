"""pytest fixtures：全部使用 tmp_path 生成的小型数据库，不污染 data/。"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import Settings
from app.core.executor import SqlExecutor
from app.core.guard import SqlGuard
from app.core.pipeline import Pipeline
from app.core.semantic import SemanticLayer
from app.db import MetaStore
from app.llm.mock import MockLLM
from app.main import create_app
from scripts.seed_demo import seed_business_db


@pytest.fixture(scope="session")
def semantic() -> SemanticLayer:
    return SemanticLayer.load(REPO_ROOT / "config" / "semantic.yml")


@pytest.fixture(scope="session")
def business_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db_path = tmp_path_factory.mktemp("business") / "demo.db"
    seed_business_db(db_path, users=40, products=8, orders=600, refunds=40, seed=7)
    return db_path


@pytest.fixture
def settings(tmp_path: Path, business_db: Path) -> Settings:
    return Settings(
        llm_provider="mock",
        business_db_path=business_db,
        meta_db_path=tmp_path / "meta.db",
        semantic_config_path=REPO_ROOT / "config" / "semantic.yml",
        max_rows=200,
        query_timeout_seconds=2.0,
        max_retries=2,
    )


@pytest.fixture
def store(settings: Settings) -> Iterator[MetaStore]:
    meta_store = MetaStore(settings.meta_db_path)
    meta_store.init_schema()
    yield meta_store
    meta_store.close()


@pytest.fixture
def executor(settings: Settings) -> SqlExecutor:
    return SqlExecutor(
        settings.business_db_path,
        max_rows=settings.max_rows,
        timeout_seconds=settings.query_timeout_seconds,
    )


@pytest.fixture
def guard(semantic: SemanticLayer) -> SqlGuard:
    return SqlGuard(list(semantic.tables), max_rows=200)


@pytest.fixture
def mock_llm(semantic: SemanticLayer) -> MockLLM:
    return MockLLM(semantic, max_rows=200)


@pytest.fixture
def pipeline(
    settings: Settings,
    semantic: SemanticLayer,
    store: MetaStore,
    executor: SqlExecutor,
    guard: SqlGuard,
    mock_llm: MockLLM,
) -> Pipeline:
    return Pipeline(
        settings=settings,
        semantic=semantic,
        llm=mock_llm,
        executor=executor,
        guard=guard,
        store=store,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client