import asyncio
import csv
import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from onceonly import api
from onceonly.api import create_app
from onceonly.store import Store


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "lab.db"), base_url="http://127.0.0.1") as http:
        yield http


@pytest.fixture
def run(client):
    response = client.post("/api/runs", json={})
    assert response.status_code == 201
    return "/api/runs/" + response.json()["id"]


def reserve(client, run, key, quantity=1):
    return client.post(
        run + "/reservations", json={"quantity": quantity}, headers={"Idempotency-Key": key}
    )


def test_twenty_http_calls_one_reservation(client, run):
    with ThreadPoolExecutor(20) as pool:
        replies = list(pool.map(lambda _: reserve(client, run, "order-01"), range(20)))
    assert all(r.status_code == 201 for r in replies)
    assert len({r.content for r in replies}) == 1
    assert sum(r.headers["Idempotency-Replayed"] == "true" for r in replies) == 19
    assert {int(r.headers["X-Attempt-Number"]) for r in replies} == set(range(1, 21))
    detail = client.get(run).json()
    assert (detail["total"], detail["created"], detail["remaining"]) == (20, 1, 99)
    assert client.get("/api/runs").json()[0] == {k: v for k, v in detail.items() if k != "attempts"}


def test_conflict_does_not_replace_the_saved_response(client, run):
    first = reserve(client, run, "test2", 2)
    conflict = reserve(client, run, "test2", 3)
    assert conflict.status_code == 409 and conflict.json() == {"error": "key_mismatch"}
    retry = reserve(client, run, "test2", 2)
    assert first.content == retry.content
    report = client.get(run).json()
    assert report["attempts"][1]["response"] == conflict.json()
    assert report["remaining"] == 98 and report["conflicts"] == 1


def test_declined_reservations_have_stable_responses(client, run):
    reserve(client, run, "A", 98)
    declined = reserve(client, run, "B", 3)
    reserve(client, run, "C", 2)
    retry = reserve(client, run, "B", 3)
    assert declined.json() == {"error": "insufficient_stock", "remaining": 2}
    assert declined.content == retry.content and retry.status_code == 409
    assert retry.headers["Idempotency-Replayed"] == "true"
    assert client.get(run).json()["remaining"] == 0


def test_key_scope_is_per_run(client, run):
    second = "/api/runs/" + client.post("/api/runs", json={"stock": 5}).json()["id"]
    a = reserve(client, run, "scoped")
    b = reserve(client, second, "scoped")
    assert a.json()["reservation_id"] != b.json()["reservation_id"]
    assert client.get("/api/runs?limit=1").json()[0]["remaining"] == 4
    assert client.get(run).json()["remaining"] == 99


@pytest.mark.parametrize("key", ["", " ", "flag?", "A, B", "_x", "=SUM", "a" * 65])
def test_key_validation(client, run, key):
    assert reserve(client, run, key).status_code == 422
    assert client.get(run).json()["total"] == 0


@pytest.mark.parametrize("headers", [[], [("Idempotency-Key", "a"), ("Idempotency-Key", "b")]])
def test_key_must_appear_once(client, run, headers):
    assert (
        client.post(run + "/reservations", json={"quantity": 1}, headers=headers).status_code == 422
    )


@pytest.mark.parametrize("quantity", [True, False, "1", 2.0, None, 0, -1, 101])
def test_strict_integer_quantity(client, run, quantity):
    assert reserve(client, run, "foo", quantity).status_code == 422
    assert client.get(run).json()["remaining"] == 100


@pytest.mark.parametrize(
    "config",
    [{"scenario": "other"}, {"planned": 51}, {"stock": 0}, {"quantity": 0}, {"extra": "x"}],
)
def test_invalid_run_config(client, config):
    assert client.post("/api/runs", json=config).status_code == 422
    assert client.get("/api/runs").json() == []


def test_export_matches_journal(client, run):
    for count in (2, 2, 8):
        reserve(client, run, "export-me", count)
    download = client.get(run + "/export")
    assert download.json() == client.get(run).json()
    assert "attachment" in download.headers["Content-Disposition"]
    report = client.get(run + "/export?format=csv")
    rows = list(csv.DictReader(io.StringIO(report.text)))
    assert [a["outcome"] for a in rows] == ["created", "replayed", "conflict"]
    assert rows[0]["reservation_id"] == rows[1]["reservation_id"] != ""
    assert rows[2]["status"] == "409" and not rows[2]["reservation_id"]


def test_local_browser_policy(client):
    assert client.get("/api/health").json()["service"] == "OnceOnly"
    assert client.get("/api/runs", headers={"Host": "other.invalid"}).status_code == 400
    assert (
        client.post("/api/runs", headers={"Origin": "https://other.invalid"}, json={}).status_code
        == 403
    )
    assert (
        client.post("/api/runs", headers={"Origin": "http://127.0.0.1"}, json={}).status_code == 201
    )
    assert client.get("/api/runs").headers["Cache-Control"] == "no-store"
    assert client.get("/api/runs/missing").status_code == 404
    assert reserve(client, "/api/runs/missing", "K").status_code == 404


def test_timeout_delays_only_the_first_response_after_commit(client, monkeypatch):
    started = Event()
    resume = Event()

    async def hold_response(seconds):
        assert seconds == 1.2
        started.set()
        assert await asyncio.to_thread(resume.wait, 10)

    monkeypatch.setattr(api, "sleep", hold_response)
    run = "/api/runs/" + client.post("/api/runs", json={"scenario": "timeout"}).json()["id"]
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(reserve, client, run, "late")
        try:
            assert started.wait(5)
            assert client.get(run).json()["remaining"] == 99
            second = reserve(client, run, "late")
            assert second.headers["Idempotency-Replayed"] == "true"
            assert not first.done()
        finally:
            resume.set()
        assert first.result().content == second.content
    assert [a["delay_ms"] for a in client.get(run).json()["attempts"]] == [1200, 0]


def test_busy_response_has_retry_instructions(client, run, monkeypatch):
    def busy(*args):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as m:
        m.setattr(Store, "reserve", busy)
        response = reserve(client, run, "retry-me")
        assert response.status_code == 503 and response.headers["Retry-After"] == "1"
    assert reserve(client, run, "retry-me").headers["X-Attempt-Number"] == "1"


def test_openapi_includes_the_key_and_both_decisions(client):
    spec = client.get("/openapi.json").json()["paths"]["/api/runs/{run_id}/reservations"]["post"]
    header = next(field for field in spec["parameters"] if field["in"] == "header")
    assert header["name"] == "Idempotency-Key" and header["required"]
    assert header["schema"]["type"] == "string"
    for code in ["201", "409"]:
        entry = spec["responses"][code]
        assert entry["content"]["application/json"]["schema"]
        assert "Idempotency-Replayed" in entry["headers"]


def test_offline_assets_are_served(client):
    page = client.get("/")
    assert page.status_code == 200 and 'id="run"' in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    for name in ["app.js", "lab.js", "app.css", "trace.js", "fonts/inter-latin.woff2"]:
        assert client.get("/" + name).status_code == 200
