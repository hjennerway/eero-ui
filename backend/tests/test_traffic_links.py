from datetime import UTC, datetime
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

from app.plugins.traffic import links
from app.plugins.traffic.plugin import vpn_summary
from app.services.switches import normalize_ports


def test_link_accounting():
    old = dict(
        kind="port",
        status="up",
        identity="port1",
        speed=100,
        time=100,
        counters=dict(rx=0, tx=20, rx_errors=0, tx_errors=2),
    )
    row = {
        **old,
        "time": 160,
        "counters": dict(rx=75000000, tx=20, rx_errors=2, tx_errors=3),
    }
    values = links.measure(row, old)
    assert values["rx_mbps"] == 10 and values["tx_mbps"] == 0
    assert values["utilization"] == 10 and values["errors"] == 3
    assert "discards" not in values
    for overrides in (
        dict(identity="new"),
        dict(time=400),
        dict(time=100),
        dict(counters={"tx": 0}),
        dict(counters={"discontinuity": 1}),
    ):
        assert links.measure({**row, **overrides}, old) == {}
    assert links.measure({**row, "status": "down"}, old) == {"transitions": 1}
    assert links.measure(row, None) == {}
    guest = {
        **old,
        "kind": "guest",
        "status": "running",
        "counters": dict(rx=0, uptime=60),
    }
    assert (
        links.measure({**guest, "time": 700, "counters": dict(rx=1, uptime=12)}, guest)
        == {}
    )


async def test_collector_isolation_and_no_duplicate_guest_samples(monkeypatch):
    monkeypatch.setattr(links, "time", lambda: 1600)

    def at(t):
        return datetime.fromtimestamp(t, UTC).isoformat()

    guest = Obj(
        id="lxc:1",
        name="dns",
        kind="lxc",
        status="running",
        netin=20,
        netout=70,
        uptime=60,
        template=False,
        eero_device_ids=[],
    )
    snap = Obj(
        stale=False,
        collected_at=at(1000),
        nodes=[Obj(id="pve", name="pve", guests=[guest])],
    )
    entry = Obj(config=Obj(url="local"), snapshot=snap)
    app = Obj(state=Obj(virtualization=Obj(entries={"home": entry})))
    monitor = links.LinkMonitor(app)
    config = Obj(name="Switch", id="edge", network_id="other", host="192.168.1.2")
    monkeypatch.setattr(links, "read_switch_configs", lambda *_: [config])
    port = normalize_ports(
        {
            name: {(5,): v}
            for name, v in dict(
                if_type=6, if_status=1, if_high_speed=100, rx=0, tx=10
            ).items()
        }
    )[0]
    switch = Obj(ports=[port], mac="a", observed_at=at(1540), warnings=[])
    monkeypatch.setattr(monitor, "switch", AsyncMock(return_value=switch))
    write = AsyncMock()
    monkeypatch.setattr(links.victoria_client, "write", write)
    monkeypatch.setattr(
        links.victoria_client, "query", AsyncMock(return_value={"data": {"result": []}})
    )
    await monitor.collect()
    assert monitor.rows["home"][0]["values"] == {}
    port.counters["rx"] = 7500000
    switch.observed_at = at(1600)
    guest.uptime = 660
    guest.netin += 75000000
    snap.collected_at = at(1600)
    await monitor.collect()
    for network in ("home", "other"):
        response = await monitor.snapshot(network)
        assert len(response["rows"]) == 1
        assert response["rows"][0]["values"]["rx_mbps"] == 1
        assert "counters" not in response["rows"][0]
    await monitor.collect()
    assert write.await_count == 2
    snap.stale = True
    await monitor.collect()
    assert (await monitor.snapshot("home"))["rows"] == []


def test_stale_vpn_is_hidden():
    state = Obj(
        vpn=Obj(
            snapshot=Obj(
                status="connected",
                stale=False,
                collected_at=datetime.fromtimestamp(100, UTC),
            )
        )
    )
    assert vpn_summary(state, 200) == {"status": "stale"}
