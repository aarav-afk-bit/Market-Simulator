import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def test_pages_and_removed_features(client):
    assert "How to play" in client.get("/tutorial").text
    assert client.get("/").status_code == 200 and client.get("/admin").status_code == 200
    for gone in ("/api/chain?underlying=NIFTY", "/api/analysis?symbol=TCS", "/api/screener", "/api/algos"):
        assert client.get(gone).status_code == 404


def test_live_endpoint_gzip_and_cache_headers(client):
    r = client.get("/api/live", headers={"Accept-Encoding": "gzip"})
    j = r.json()
    assert r.status_code == 200 and j["state"]["status"] and len(j["quotes"]["quotes"]) > 20
    assert r.headers.get("content-encoding") == "gzip" and "s-maxage=2" in r.headers["cache-control"]
    assert "s-maxage=3600" in client.get("/static/app.js").headers["cache-control"]
    kinds = {q["cls"] for q in j["quotes"]["quotes"]}
    assert {"Equity", "Index", "Bond", "FX", "Commodity"} <= kinds
    assert not any("FUT" in q["symbol"] or q["kind"] == "option" for q in j["quotes"]["quotes"])
