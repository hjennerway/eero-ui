"""Export minimal nDPI flow summaries from a dedicated monitor NIC."""

import argparse
import logging
from datetime import UTC, datetime
from ipaddress import ip_address, ip_network
from json import dumps
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Event, Thread


def summarize(flow, networks):
    local = [
        any(ip_address(address) in net for net in networks)
        for address in (flow.src_ip, flow.dst_ip)
    ]
    if local[0] == local[1]:
        return None
    name = flow.application_name
    if not name or flow.application_is_guessed or name.lower() == "unknown":
        name = "Unknown"
    return dict(
        event_type="application",
        client=flow.src_ip if local[0] else flow.dst_ip,
        mac=flow.src_mac if local[0] else flow.dst_mac,
        application=name,
        bytes=flow.bidirectional_bytes,
        timestamp=datetime.fromtimestamp(
            flow.bidirectional_last_seen_ms / 1000, UTC
        ).isoformat(),
    )


def main():
    from nfstream import NFStreamer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--lan", action="append", required=True, type=ip_network)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    stream = NFStreamer(
        source=args.interface,
        promiscuous_mode=True,
        active_timeout=60,
        idle_timeout=15,
        n_dissections=20,
    )
    logger = logging.getLogger("traffic")
    logger.setLevel(logging.INFO)
    logger.addHandler(
        RotatingFileHandler(args.output, maxBytes=16 * 1024 * 1024, backupCount=1)
    )
    done = Event()

    def heartbeat():
        while not done.wait(30):
            logger.info(
                dumps(
                    dict(
                        event_type="heartbeat", timestamp=datetime.now(UTC).isoformat()
                    )
                )
            )

    Thread(target=heartbeat, daemon=True).start()
    try:
        for flow in stream:
            record = summarize(flow, args.lan)
            if record:
                logger.info(dumps(record))
    finally:
        done.set()


if __name__ == "__main__":
    main()
