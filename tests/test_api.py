from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "test.db")
    with TestClient(main.app) as test_client:
        yield test_client


def test_health_and_home(client):
    assert client.get("/api/health").json()["status"] == "ok"
    assert "PaisaTrack" in client.get("/").text


def test_create_summary_delete_transaction(client):
    response = client.post("/api/transactions", json={
        "kind": "income", "amount_paise": 125050, "category": "Salary",
        "note": "Monthly pay", "happened_on": date.today().isoformat()
    })
    assert response.status_code == 201
    transaction_id = response.json()["id"]
    month = date.today().strftime("%Y-%m")
    summary = client.get("/api/summary", params={"month": month}).json()
    assert summary["income_paise"] == 125050
    assert summary["expenses_paise"] == 0
    assert client.delete(f"/api/transactions/{transaction_id}").status_code == 204
    assert client.get("/api/transactions", params={"month": month}).json() == []


def test_budget_progress_and_csv(client):
    month = date.today().strftime("%Y-%m")
    client.post("/api/transactions", json={
        "kind": "expense", "amount_paise": 25000, "category": "Food",
        "happened_on": date.today().isoformat()
    })
    response = client.put("/api/budgets", json={
        "month": month, "category": "Food", "amount_paise": 100000
    })
    assert response.status_code == 200
    budget = client.get("/api/budgets", params={"month": month}).json()[0]
    assert budget["spent_paise"] == 25000
    assert budget["progress"] == 25
    exported = client.get("/api/export.csv", params={"month": month})
    assert exported.status_code == 200
    assert "amount_paise" in exported.text


def test_invalid_month_is_rejected(client):
    assert client.get("/api/summary", params={"month": "2026-99"}).status_code == 422
