"""The /metrics surface: correct exposition, closed label sets, and the token
wall. The adversarial concern is CARDINALITY — an attacker (or a crawler) must
not be able to mint a new time series per probed URL, or the metrics store
becomes the outage.
"""

import pytest
from fastapi.testclient import TestClient

from ontology_engine.runtime import metrics
from ontology_engine.runtime.app import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_metrics():
    metrics.reset()
    yield
    metrics.reset()


def test_requests_are_labelled_by_route_template_not_raw_path(conn, bearer):
    """Two different object types, one series: the label is /objects/{type}."""
    headers = bearer("alice")
    client.get("/objects/nonexistent_a", headers=headers)
    client.get("/objects/nonexistent_b", headers=headers)

    body = client.get("/metrics").text
    assert 'route="/objects/{type}"' in body
    assert "nonexistent_a" not in body, "raw paths must never become labels"


def test_a_probing_crawler_cannot_mint_series(conn):
    for i in range(5):
        client.get(f"/no/such/path/{i}")
    body = client.get("/metrics").text
    assert 'route="unmatched"' in body
    assert "/no/such/path" not in body


def test_status_is_bucketed_to_its_class(conn, bearer):
    client.get("/objects/whatever", headers=bearer("alice"))   # 404 -> 4xx
    body = client.get("/metrics").text
    assert 'status="4xx"' in body
    assert 'status="404"' not in body


def test_latency_histogram_is_well_formed(conn):
    client.get("/health")
    body = client.get("/metrics").text
    assert "# TYPE oe_request_seconds histogram" in body
    assert 'oe_request_seconds_bucket{le="+Inf",route="/health"}' in body
    assert "oe_request_seconds_sum" in body and "oe_request_seconds_count" in body
    # bucket counts are cumulative: +Inf equals _count
    inf = next(l for l in body.splitlines()
               if l.startswith('oe_request_seconds_bucket{le="+Inf",route="/health"}'))
    count = next(l for l in body.splitlines()
                 if l.startswith('oe_request_seconds_count{route="/health"}'))
    assert inf.split()[-1] == count.split()[-1]


def test_login_outcomes_are_counted(conn, passwords):
    client.post("/auth/token", json={"username": "alice", "password": "wrong-wrong-wrong"})
    client.post("/auth/token", json={"username": "alice", "password": passwords["alice"]})
    body = client.get("/metrics").text
    assert 'oe_logins_total{outcome="failure"} 1' in body
    assert 'oe_logins_total{outcome="success"} 1' in body


def test_pool_and_uptime_gauges_are_present(conn):
    body = client.get("/metrics").text
    assert "oe_process_uptime_seconds" in body
    assert "oe_db_pool_size" in body


def test_the_token_wall(conn, monkeypatch):
    """With OE_METRICS_TOKEN set, the endpoint refuses everything but the exact
    bearer — a scraper is a machine with a shared secret, not a person."""
    monkeypatch.setenv("OE_METRICS_TOKEN", "scrape-secret-1")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics",
                      headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = client.get("/metrics", headers={"Authorization": "Bearer scrape-secret-1"})
    assert ok.status_code == 200 and "oe_process_uptime_seconds" in ok.text


def test_security_headers_travel_with_the_app(conn):
    """The CSP must not exist only at the Caddy edge: a tenant fronted by
    different ingress (or bare docker run) still serves the console with a
    policy attached."""
    r = client.get("/health")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_histogram_buckets_are_monotonic_and_valid(conn):
    """The regression pin for the double-cumulation bug: observe() stored
    cumulatively AND render() cumulated, so buckets exceeded +Inf and p99 —
    the number OPERATIONS.md says to alert on — was garbage. A histogram is
    valid iff bucket counts are non-decreasing and le=+Inf equals _count."""
    metrics.observe("oe_request_seconds", 0.002, {"route": "/pin"})   # bucket 0.005
    metrics.observe("oe_request_seconds", 0.05, {"route": "/pin"})    # bucket 0.1
    metrics.observe("oe_request_seconds", 9.0, {"route": "/pin"})     # +Inf only

    lines = [l for l in metrics.render().splitlines()
             if l.startswith("oe_request_seconds_bucket") and "/pin" in l]
    counts = [int(l.rsplit(" ", 1)[1]) for l in lines]
    assert counts == sorted(counts), f"buckets must be non-decreasing: {counts}"
    assert counts == [1, 1, 2, 2, 2, 2, 3], \
        "exactly one observation per fitting bucket, cumulated once"


def test_invented_http_verbs_cannot_mint_series(conn):
    client.request("QUERY", "/health")
    client.request("MADEUP", "/health")
    body = client.get("/metrics").text
    assert 'method="QUERY"' not in body and 'method="MADEUP"' not in body
    assert 'method="other"' in body
