"""Authenticated per-network sensor summaries and client availability."""

import asyncio
import json
import math
import os
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path
from time import time
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Query

from ...config import settings
from ...deps import require_auth, validate_request_path_ids
from ...services.victoria import victoria_client
from ...transformers import extract_list, normalize_network
from .. import Plugin, stop_task
from .links import LinkMonitor

router = APIRouter(dependencies=[Depends(validate_request_path_ids)])
LIMIT = 4 * 1024 * 1024


def read_feed(path: Path, now: float, *, ids: bool):
    """Read a bounded tail, ignoring unfinished lines and unrelated EVE fields."""
    result = dict(status="missing", latest=None, truncated=False, skipped=0, rows=[])
    try:
        with path.open("rb") as stream:
            offset = max(0, stream.seek(0, 2) - LIMIT)
            stream.seek(offset)
            data = stream.read(LIMIT)
    except FileNotFoundError:
        return result
    except OSError:
        return {**result, "status": "unreadable"}
    result["truncated"] = bool(offset)
    totals = Counter()
    latest = 0
    for line in data.split(b"\n")[int(bool(offset)) : -1]:
        try:
            if len(line) > 65536:
                raise ValueError
            row = json.loads(line)
            event = row["event_type"]
            if event not in (
                ("alert", "stats") if ids else ("application", "heartbeat")
            ):
                continue
            stamp = datetime.fromisoformat(row["timestamp"])
            if stamp.tzinfo is None or stamp.timestamp() > now + 60:
                raise ValueError
            ts = stamp.timestamp()
            if ts >= now - 3600 and event == "alert":
                alert = row["alert"]
                result["rows"].append(
                    dict(
                        time=ts,
                        severity=int(alert["severity"]),
                        name=str(alert["signature"])[:200],
                        sid=int(alert["signature_id"]),
                        source=str(ip_address(row["src_ip"])),
                        destination=str(ip_address(row["dest_ip"])),
                        action=str(alert.get("action", "unknown"))[:32],
                    )
                )
            elif ts >= now - 3600 and event == "application":
                size = row["bytes"]
                if type(size) is not int or not 0 <= size <= 2**53 - 1:
                    raise ValueError
                key = (
                    str(row["application"])[:96],
                    str(ip_address(row["client"])),
                    str(row["mac"])[:17].lower(),
                )
                totals[key] += size
            latest = max(latest, ts)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            RecursionError,
            OSError,
        ):
            result["skipped"] += 1
    result["latest"] = latest or None
    result["status"] = (
        ("live" if now - latest <= 180 else "stale") if latest else "no readings"
    )
    if ids:
        result["rows"].sort(key=lambda item: item["time"], reverse=True)
    else:
        result["rows"] = [
            dict(name=name, client=client, mac=mac, bytes=size)
            for (name, client, mac), size in totals.most_common()
        ]
    cap = 100 if ids else 500
    result["count"] = len(result["rows"])
    result["rows"] = result["rows"][:cap]
    return result


async def availability(network_id: str):
    # Sum across label changes (roaming, renames) before dividing.
    samples = f'eero_device_connected{{network_id="{network_id}"}}[1h]'
    query = (
        f"sum by(device_id)(sum_over_time({samples})) / "
        f"sum by(device_id)(count_over_time({samples}))"
    )
    try:
        response = await victoria_client.query(query)
        values = {}
        for series in response["data"]["result"]:
            fraction = float(series["value"][1])
            if 0 <= fraction <= 1:
                values[series["metric"]["device_id"]] = round(100 * fraction, 1)
        return values
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError):
        return None


async def bandwidth(network_id: str, end: int):
    if not settings.wan_live_usage:
        return None
    try:
        response = await victoria_client.query_range(
            f'last_over_time(eero_device_wan_mbps{{network_id="{network_id}"}}[60s])',
            str(end - 59 * 60),
            str(end),
            "60s",
            nocache=True,
        )
        clients = {}
        for series in response["data"]["result"]:
            labels = series["metric"]
            direction = labels["direction"]
            if direction not in ("download", "upload"):
                continue
            points = [(float(t), float(v)) for t, v in series["values"]]
            points = [
                (t, v)
                for t, v in points
                if math.isfinite(v) and v >= 0 and end - 3600 < t <= end
            ]
            if not points:
                continue
            timestamp, rate = max(points)
            clients.setdefault(labels["device_id"], {})[direction] = {
                "recent": rate if timestamp == end else None,
                "average": sum(v for _, v in points) / len(points),
                "peak": max(v for _, v in points),
                "samples": len(points),
            }
        return clients
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError):
        return None


async def check_network(network_id, client):
    networks = extract_list(await client.get_networks(refresh_cache=False), "networks")
    if not any(normalize_network(n).get("id") == network_id for n in networks):
        raise HTTPException(404, "Network unavailable")


@router.get("/{network_id}/history")
async def history(
    network_id: str,
    kind: Literal["client", "guest", "port"],
    key: str = Query(pattern=r"^[A-Za-z0-9_.:-]{1,128}$"),
    window: Literal["1h", "6h", "24h"] = "1h",
    client=Depends(require_auth),
):
    await check_network(network_id, client)
    if kind == "client" and not settings.wan_live_usage:
        raise HTTPException(404, "Client history disabled")
    end = int(time())
    start = end - int(window[:-1]) * 3600 + 60

    async def series(direction):
        if kind == "client":
            metric = "eero_device_wan_mbps"
            labels = f'device_id="{key}",direction="{direction}"'
        else:
            metric = (
                "traffic_link_" + ("rx" if direction == "download" else "tx") + "_mbps"
            )
            labels = f'kind="{kind}",link_id="{key}"'
        result = await victoria_client.query_range(
            f'last_over_time({metric}{{network_id="{network_id}",{labels}}}[60s])',
            str(start),
            str(end),
            "60s",
            nocache=True,
        )
        return [
            dict(x=int(float(t) * 1000), y=float(v))
            for r in result["data"]["result"]
            for t, v in r["values"]
            if math.isfinite(float(v)) and float(v) >= 0
        ]

    try:
        rx, tx = await asyncio.gather(series("download"), series("upload"))
    except (
        httpx.HTTPError,
        KeyError,
        TypeError,
        ValueError,
        IndexError,
        OverflowError,
    ):
        raise HTTPException(503, "Traffic history unavailable") from None
    return dict(rx=rx, tx=tx)


def vpn_summary(state, now):
    service = getattr(state, "vpn", None)
    if not service:
        return None
    reading = service.snapshot
    if reading.status == "disabled":
        return None
    if (
        reading.stale
        or not reading.collected_at
        or now - reading.collected_at.timestamp() > 90
    ):
        return {"status": "stale"}
    return dict(
        status=reading.status,
        interface=reading.interface,
        flows=reading.flow_summary,
        download=reading.download_mbps,
        upload=reading.upload_mbps,
    )


@router.get("/{network_id}")
async def insights(request: Request, network_id: str, client=Depends(require_auth)):
    await check_network(network_id, client)
    directory = Path(os.getenv("EERO_DASHBOARD_TRAFFIC_DIR", "/traffic")) / network_id
    now = time()
    monitor = getattr(request.app.state, "traffic", None)
    apps, ids, history, rates, links = await asyncio.gather(
        asyncio.to_thread(read_feed, directory / "applications.jsonl", now, ids=False),
        asyncio.to_thread(read_feed, directory / "eve.json", now, ids=True),
        availability(network_id),
        bandwidth(network_id, int(now)),
        monitor.snapshot(network_id) if monitor else asyncio.sleep(0, result=None),
    )
    return dict(
        applications=apps,
        alerts=ids,
        availability=history,
        wan_enabled=settings.wan_live_usage,
        bandwidth=rates,
        links=links,
        vpn=vpn_summary(request.app.state, now),
    )


@asynccontextmanager
async def lifespan(app):
    monitor = LinkMonitor(app)
    app.state.traffic = monitor
    task = asyncio.create_task(monitor.run())
    try:
        yield
    finally:
        await stop_task(task)
        app.state.traffic = None


plugin = Plugin(id="traffic", router=router, lifespan=lifespan)
