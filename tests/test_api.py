"""API 测试：health / catalog / query / runs / SSE / 静态资源。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["code"] == 0
    data = payload["data"]
    assert data["status"] == "ok"
    assert data["provider"] == "mock"
    assert data["business_db_ready"] is True


def test_catalog(client: TestClient) -> None:
    response = client.get("/api/catalog")
    assert response.status_code == 200
    data = response.json()["data"]
    assert len(data["tables"]) == 5
    assert len(data["metrics"]) >= 8
    assert len(data["examples"]) >= 3
    assert any(metric["name"] == "gmv" for metric in data["metrics"])


def test_examples(client: TestClient) -> None:
    response = client.get("/api/examples")
    assert response.status_code == 200
    assert len(response.json()["data"]["examples"]) >= 3


def test_query_success(client: TestClient) -> None:
    response = client.post("/api/query", json={"question": "2025 年每个月的 GMV 趋势"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["code"] == 0
    data = payload["data"]
    assert data["sql"].startswith("SELECT")
    assert data["row_count"] > 0
    assert data["rows"]
    assert data["chart"]["type"] == "line"
    assert data["schema_link_token_saving"] > 0
    assert data["tokens"]["total"] > 0
    assert data["provider"] == "mock"


def test_query_validation_error(client: TestClient) -> None:
    response = client.post("/api/query", json={"question": "   "})
    assert response.status_code == 422
    payload = response.json()
    assert payload["code"] == 40000
    assert payload["message"]


def test_query_rejects_drop(client: TestClient) -> None:
    response = client.post("/api/query", json={"question": "DROP TABLE users"})
    assert response.status_code == 400
    payload = response.json()
    assert payload["code"] == 40010
    assert "SELECT" in payload["message"]


def test_query_rejects_multi_statement(client: TestClient) -> None:
    response = client.post(
        "/api/query", json={"question": "SELECT * FROM users; DROP TABLE users;"}
    )
    assert response.status_code == 400
    assert "单条" in response.json()["message"]


def test_query_rejects_system_table(client: TestClient) -> None:
    response = client.post("/api/query", json={"question": "SELECT * FROM sqlite_master"})
    assert response.status_code == 400
    assert "白名单" in response.json()["message"]


def test_query_rejects_unknown_table(client: TestClient) -> None:
    response = client.post("/api/query", json={"question": "SELECT * FROM secret_table"})
    assert response.status_code == 400
    assert "白名单" in response.json()["message"]


def test_runs_and_detail(client: TestClient) -> None:
    client.post("/api/query", json={"question": "各城市的订单数排名"})
    runs_response = client.get("/api/runs?limit=5")
    assert runs_response.status_code == 200
    runs = runs_response.json()["data"]["runs"]
    assert runs
    run_id = runs[0]["id"]

    detail_response = client.get(f"/api/runs/{run_id}")
    assert detail_response.status_code == 200
    detail = detail_response.json()["data"]
    assert detail["run"]["id"] == run_id
    assert detail["steps"]
    assert detail["sql"]


def test_run_not_found(client: TestClient) -> None:
    response = client.get("/api/runs/999999")
    assert response.status_code == 404
    assert response.json()["code"] == 40400


def test_query_stream_sse(client: TestClient) -> None:
    with client.stream(
        "POST", "/api/query/stream", json={"question": "整体退款率是多少？"}
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        body = "".join(response.iter_text())
    assert "event: step" in body
    assert "event: result" in body
    assert "semantic_search" in body
    assert "run_id" in body


def test_static_index(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "InsightSQL" in response.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/vendor/echarts.min.js").status_code == 200