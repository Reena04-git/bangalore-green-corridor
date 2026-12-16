"""API smoke tests (no SUMO needed). Run: PYTHONPATH=. pytest -q backend/tests/test_api.py"""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from backend.api.main import app  # noqa: E402

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_replay_listing_and_fetch():
    listing = client.get("/api/replays").json()
    assert isinstance(listing, list)
    if not listing:
        pytest.skip("no replay files present")
    first = listing[0]
    assert {"id", "scenario", "controller", "seed", "route_id"} <= set(first)
    replay = client.get(f"/api/replays/{first['id']}").json()
    assert {"header", "frames", "events"} <= set(replay)
    assert replay["frames"]


@pytest.mark.parametrize("bad_id", ["nope", "../../etc/passwd", "..%2f..%2fsecret", "index"])
def test_unknown_or_unsafe_ids_are_404(bad_id):
    assert client.get(f"/api/replays/{bad_id}").status_code == 404


def test_results_file():
    response = client.get("/api/results")
    if response.status_code == 404:
        pytest.skip("web_results.json not built")
    assert "rows" in response.json()
