import json
import runpy
from datetime import UTC, datetime
from ipaddress import ip_network
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.deps import require_auth
from app.config import settings
from app.plugins import install_plugins, load_plugins
from app.plugins.traffic.plugin import read_feed, victoria_client
from app.plugins.traffic.plugin import bandwidth


async def test_bandwidth_sparse_samples(monkeypatch):
    query = AsyncMock(
        return_value={
            "data": {
                "result": [
                    {
                        "metric": {"device_id": "a", "direction": "download"},
                        "values": [[9820, "3"], [9940, "0"]],
                    }
                ]
            }
        }
    )
    monkeypatch.setattr(victoria_client, "query_range", query)
    monkeypatch.setattr(settings, "wan_live_usage", False)
    assert await bandwidth("123", 10000) is None
    query.assert_not_called()
    monkeypatch.setattr(settings, "wan_live_usage", True)
    assert await bandwidth("123", 10000) == {
        "a": {"download": {"average": 1.5, "samples": 2, "recent": None, "peak": 3}}
    }
    assert 'network_id="123"' in query.call_args.args[0]


def test_sensor_to_dashboard(tmp_path):
    summarize = runpy.run_path(
        str(Path(__file__).parents[2] / "scripts/traffic_sensor.py")
    )["summarize"]
    flow = SimpleNamespace(
        src_ip="203.0.113.9",
        dst_ip="192.168.1.5",
        dst_mac="ab:cd:ef:00:00:01",
        application_name="TLS.Netflix",
        application_is_guessed=False,
        bidirectional_bytes=456,
        bidirectional_last_seen_ms=1700000000000,
    )
    lan = [ip_network("192.168.1.0/24")]
    record = summarize(flow, lan)
    assert record["client"] == flow.dst_ip
    flow.application_is_guessed = True
    assert summarize(flow, lan)["application"] == "Unknown"
    flow.src_ip = "192.168.1.6"
    assert summarize(flow, lan) is None
    path = tmp_path / "applications.jsonl"
    path.write_text((json.dumps(record) + "\n") * 2 + "bad\n{")
    data = read_feed(path, 1700000001, ids=False)
    assert data["rows"] == [
        dict(name="TLS.Netflix", client=flow.dst_ip, mac=flow.dst_mac, bytes=912)
    ]
    assert data["skipped"] == 1
    assert read_feed(path, 1700004000, ids=False)["rows"] == []


def test_alerts(tmp_path):
    path = tmp_path / "eve.json"
    assert read_feed(path, 1700000000, ids=True)["status"] == "missing"
    event = dict(
        timestamp=datetime.fromtimestamp(1700000000, UTC).isoformat(),
        event_type="alert",
        src_ip="192.168.1.5",
        dest_ip="203.0.113.9",
        payload="sensitive",
        alert=dict(signature="Example", signature_id=1, severity=2, action="allowed"),
    )
    path.write_text(json.dumps(event) + "\n")
    feed = read_feed(path, 1700000200, ids=True)
    assert feed["status"] == "stale"
    assert feed["rows"][0]["name"] == "Example"
    assert "sensitive" not in str(feed)
    path.write_text(json.dumps({**event, "event_type": "stats"}) + "\n")
    feed = read_feed(path, 1700000001, ids=True)
    assert feed["status"] == "live" and not feed["rows"]


async def test_network_scope(monkeypatch, tmp_path):
    app = FastAPI()
    install_plugins(app, load_plugins(["traffic"]))
    monkeypatch.setenv("EERO_DASHBOARD_TRAFFIC_DIR", str(tmp_path))
    query = AsyncMock(
        return_value={
            "data": {"result": [{"metric": {"device_id": "abc"}, "value": [0, "0.75"]}]}
        }
    )
    monkeypatch.setattr(victoria_client, "query", query)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/api/traffic/123")).status_code == 401
        app.dependency_overrides[require_auth] = lambda: SimpleNamespace(
            get_networks=AsyncMock(return_value=[{"url": "/2.2/networks/123"}])
        )
        assert (await client.get("/api/traffic/456")).status_code == 404
        query.assert_not_called()
        response = await client.get("/api/traffic/123")
        assert response.json()["availability"] == {"abc": 75}
        assert 'network_id="123"' in query.call_args.args[0]
        metrics = AsyncMock(
            return_value={
                "data": {
                    "result": [{"values": [[100, "0"], [120, "NaN"], [180, "2.5"]]}]
                }
            }
        )
        monkeypatch.setattr(victoria_client, "query_range", metrics)
        path = "/api/traffic/123/history?kind=port&window=6h&key="
        assert (await client.get(path + "bad%22key")).status_code == 422
        assert (
            await client.get(path.replace("123", "456") + "office:1")
        ).status_code == 404
        metrics.assert_not_called()
        series = await client.get(path + "office:1")
        assert series.json()["rx"] == [{"x": 100000, "y": 0}, {"x": 180000, "y": 2.5}]
        assert 'link_id="office:1"' in metrics.call_args.args[0]
