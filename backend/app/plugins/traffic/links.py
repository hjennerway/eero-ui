"""Passive link accounting from IF-MIB and cached Proxmox inventory."""

import asyncio
import logging
import math
from datetime import datetime
from pathlib import Path
from time import time

import httpx

from ...config import settings
from ...services.switch_settings import read_switch_configs
from ...services.switches import poll_switch
from ...services.victoria import Sample, VictoriaWriteError, victoria_client

_LOG = logging.getLogger(__name__)


def delta(current, previous, key):
    a, b = current.get(key), previous.get(key)
    return a - b if a is not None and b is not None and a >= b else None


def measure(row, old):
    """Never bridge a reboot, migration, counter reset or collection outage."""
    if not old or row["identity"] != old["identity"]:
        return {}
    dt = row["time"] - old["time"]
    if dt <= 0 or dt > (1500 if row["kind"] == "guest" else 240):
        return {}
    current, previous = row["counters"], old["counters"]
    if row["status"] != old["status"]:
        return {} if "unknown" in (old["status"], row["status"]) else {"transitions": 1}
    if current.get("discontinuity") != previous.get("discontinuity"):
        return {}
    if (
        "uptime" in current
        and "uptime" in previous
        and abs(current["uptime"] - previous["uptime"] - dt) > 30
    ):
        return {}
    changes = {key: delta(current, previous, key) for key in current}
    values = {"transitions": 0}
    if any(
        key in current and key in previous and changes[key] is None
        for key in ("rx", "tx")
    ):
        return {}
    if row["status"] not in ("up", "running"):
        return values if row["status"] != "unknown" else {}
    for key in ("rx", "tx"):
        if changes.get(key) is not None:
            values[key + "_mbps"] = changes[key] * 8 / dt / 1e6
            values[key + "_bytes"] = changes[key]
    if row.get("speed") and "rx_mbps" in values and "tx_mbps" in values:
        values["utilization"] = (
            100 * max(values["rx_mbps"], values["tx_mbps"]) / row["speed"]
        )
    for key in ("rx_errors", "tx_errors", "rx_discards", "tx_discards"):
        if changes.get(key) is not None:
            values[key] = changes[key]
    for key in ("errors", "discards"):
        if "rx_" + key in values and "tx_" + key in values:
            values[key] = values["rx_" + key] + values["tx_" + key]
    return values


class LinkMonitor:
    def __init__(self, app):
        self.app = app
        self.previous = {}
        self.rows = {}
        self.warnings = {}
        self.failed = False
        self.slots = asyncio.Semaphore(4)

    async def switch(self, config):
        async with self.slots:
            return await poll_switch(config, traffic=True)

    async def collect(self):
        rows = {}
        warnings = {}
        samples = []
        previous = {}

        def record(network, row):
            key = (network, row["kind"], row["id"])
            previous[key] = row
            old = self.previous.get(key)
            if (
                old
                and old["time"] == row["time"]
                and old["identity"] == row["identity"]
            ):
                row["values"] = old["values"]
            else:
                values = measure(row, old)
                row["values"] = values
                labels = dict(network_id=network, kind=row["kind"], link_id=row["id"])
                measured = {**values, "online": int(row["status"] in ("up", "running"))}
                if row["status"] == "unknown":
                    measured.pop("online")
                for metric, value in measured.items():
                    samples.append(
                        Sample(
                            "traffic_link_" + metric,
                            value,
                            int(row["time"] * 1000),
                            labels,
                        )
                    )
            rows.setdefault(network, []).append(
                {k: v for k, v in row.items() if k not in ("identity", "counters")}
            )

        try:
            configs = await asyncio.to_thread(
                read_switch_configs,
                settings.switches_file,
                Path(settings.cookie_file).with_name("topology-switch-settings.json"),
            )
            self.failed = False
        except (OSError, ValueError):
            configs = []
            self.failed = True
        results = await asyncio.gather(
            *(self.switch(c) for c in configs), return_exceptions=True
        )
        for cfg, switch in zip(configs, results, strict=True):
            network = cfg.network_id
            if isinstance(switch, BaseException) or not switch.observed_at:
                warnings.setdefault(network, []).append(f"{cfg.name}: no SNMP reading")
                continue
            if switch.warnings:
                warnings.setdefault(network, []).append(
                    f"{cfg.name}: partial SNMP reading"
                )
            for p in switch.ports:
                record(
                    network,
                    dict(
                        kind="port",
                        id=f"{cfg.id}:{p.id}",
                        name=p.name,
                        parent=cfg.name,
                        identity=(str(cfg.host), switch.mac, p.name, p.kind),
                        status=p.status,
                        speed=p.speed_mbps,
                        time=datetime.fromisoformat(switch.observed_at).timestamp(),
                        counters=p.counters.copy(),
                        detail=p.kind,
                    ),
                )

        service = getattr(self.app.state, "virtualization", None)
        if service:
            for network, entry in list(service.entries.items()):
                snap = entry.snapshot
                if snap.stale:
                    warnings.setdefault(network, []).append(
                        "Proxmox inventory is stale"
                    )
                    continue
                if not snap.collected_at:
                    continue
                try:
                    stamp = datetime.fromisoformat(snap.collected_at).timestamp()
                except (ValueError, OSError, OverflowError):
                    continue
                if not 0 <= time() - stamp <= 1500:
                    continue
                for node in snap.nodes:
                    for g in node.guests:
                        if g.template:
                            continue
                        counters = {
                            k: v
                            for k, v in (
                                ("rx", g.netin),
                                ("tx", g.netout),
                                ("uptime", g.uptime),
                            )
                            if v is not None
                        }
                        record(
                            network,
                            dict(
                                kind="guest",
                                id=g.id,
                                parent=node.name,
                                name=g.name,
                                identity=(entry.config.url, node.id, g.name),
                                status=g.status,
                                time=stamp,
                                counters=counters,
                                detail=g.kind,
                                eero_ids=g.eero_device_ids,
                            ),
                        )
        self.previous = previous
        self.rows = rows
        self.warnings = warnings
        if samples:
            try:
                await asyncio.wait_for(victoria_client.write(samples), 10)
            except (VictoriaWriteError, TimeoutError, httpx.HTTPError):
                for network in rows:
                    warnings.setdefault(network, []).append("Link history write failed")

    async def run(self):
        while True:
            try:
                await self.collect()
            except Exception:
                self.failed = True
                _LOG.warning("Traffic link collection failed. Retrying next cycle.")
            await asyncio.sleep(60)

    async def snapshot(self, network):
        rows = [
            dict(row)
            for row in self.rows.get(network, [])
            if time() - row["time"] < (1500 if row["kind"] == "guest" else 240)
        ]
        warnings = list(self.warnings.get(network, []))
        if self.failed:
            warnings.append("Some link readings are unavailable")
        if rows:
            try:
                selector = 'network_id="' + network + '"'

                async def rollup(metric, op):
                    query = f"{op}_over_time(traffic_link_{metric}{{{selector}}}[24h])"
                    result = await victoria_client.query(query)
                    return {
                        (s["metric"]["kind"], s["metric"]["link_id"]): float(
                            s["value"][1]
                        )
                        for s in result["data"]["result"]
                        if math.isfinite(float(s["value"][1]))
                    }

                (
                    peaks,
                    rx,
                    tx,
                    transitions,
                    errors,
                    discards,
                    rx_bytes,
                    tx_bytes,
                ) = await asyncio.gather(
                    rollup("utilization", "max"),
                    rollup("rx_mbps", "max"),
                    rollup("tx_mbps", "max"),
                    rollup("transitions", "sum"),
                    rollup("errors", "sum"),
                    rollup("discards", "sum"),
                    rollup("rx_bytes", "sum"),
                    rollup("tx_bytes", "sum"),
                )
                for row in rows:
                    key = (row["kind"], row["id"])
                    row.update(
                        peak=peaks.get(key),
                        peak_rx=rx.get(key),
                        peak_tx=tx.get(key),
                        transitions=transitions.get(key),
                        errors=errors.get(key),
                        discards=discards.get(key),
                        rx_bytes=rx_bytes.get(key),
                        tx_bytes=tx_bytes.get(key),
                    )
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
                warnings.append("Historical utilization unavailable")
        return dict(rows=rows, warnings=warnings)
