from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(
        "app.main.get_dashboard_summary",
        lambda provider=None, min_score=None, category=None: {
            "counts": {},
            "latest_raw_hotspots": [],
            "latest_hotspots": [],
            "top_hotspots": [],
            "latest_content": [],
            "latest_metrics": [],
            "latest_strategy_memory": [],
            "ready_publish_packages_count": 0,
            "ready_publish_packages": [],
            "quiz_products": [],
            "next_topics_count": 0,
            "next_topics": [],
        },
    )
    return TestClient(app)


def test_dashboard_summary_accessible_when_auth_disabled(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    monkeypatch.setenv("DASHBOARD_AUTH_ENABLED", "false")
    get_settings.cache_clear()

    response = client.get("/dashboard/summary")

    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_dashboard_summary_rejects_missing_token_when_auth_enabled(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    monkeypatch.setenv("DASHBOARD_AUTH_ENABLED", "true")
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "dummy-dashboard-token")
    get_settings.cache_clear()

    response = client.get("/dashboard/summary")

    assert response.status_code == 401
    assert response.json() == {"ok": False, "data": None, "error": "Dashboard authentication required."}


def test_dashboard_summary_accepts_query_token(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    monkeypatch.setenv("DASHBOARD_AUTH_ENABLED", "true")
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "dummy-dashboard-token")
    get_settings.cache_clear()

    response = client.get("/dashboard/summary?token=dummy-dashboard-token")

    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_dashboard_summary_accepts_bearer_token(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    monkeypatch.setenv("DASHBOARD_AUTH_ENABLED", "true")
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "dummy-dashboard-token")
    get_settings.cache_clear()

    response = client.get("/dashboard/summary", headers={"Authorization": "Bearer dummy-dashboard-token"})

    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_dashboard_summary_rejects_wrong_token(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    monkeypatch.setenv("DASHBOARD_AUTH_ENABLED", "true")
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "dummy-dashboard-token")
    get_settings.cache_clear()

    response = client.get("/dashboard/summary?token=wrong-token")

    assert response.status_code == 401
    assert response.json()["error"] == "Dashboard authentication required."


def test_health_does_not_require_dashboard_auth(monkeypatch: pytest.MonkeyPatch, client: TestClient) -> None:
    monkeypatch.setenv("DASHBOARD_AUTH_ENABLED", "true")
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "dummy-dashboard-token")
    get_settings.cache_clear()

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "data": {"status": "ok"}, "error": None}


def test_config_check_does_not_leak_dashboard_token(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    monkeypatch.setenv("DASHBOARD_AUTH_ENABLED", "true")
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "dummy-dashboard-token")
    get_settings.cache_clear()

    response = client.get("/config/check?mode=local")
    body = response.text

    assert response.status_code == 200
    assert response.json()["data"]["security"]["dashboard_auth_enabled"] is True
    assert "dummy-dashboard-token" not in body
