# Traffic

Open **Traffic** on the selected eero network. The bundled plugin is enabled by default. If you set an explicit plugin list, append `traffic` to `EERO_DASHBOARD_PLUGINS` and restart the backend. The page refreshes once per minute while visible.

## Start with eero only

No Pi-hole access, second NIC, mirror or routing change is required for the first two panels. The plugin makes no DNS changes. To enable per-client logging set `EERO_DASHBOARD_WAN_LIVE_USAGE=true` in the Compose .env file and recreate the dashboard container. With the Traffic plugin enabled, the existing opt-in WAN burst supplies per-device rates as well as the network total. This costs one eero cloud write per network per minute when due and a shared settle wait of about 12 seconds. MQTT alone does not opt clients into this history.

VictoriaMetrics retains `eero_device_wan_mbps` with network ID, device ID and direction under the configured retention policy. The dashboard ranks clients by combined average rates for the last hour, including clients that have since disconnected. Each direction shows the last minute, sampled average and sampled peak. Missing minutes are excluded. These are internet rates, not cumulative byte counts. Short bursts between samples can be missed. No application names, domains or packet contents come from these readings.

## Analytics using existing connections

Select a client, port or guest name for a throughput chart covering 1, 6 or 24 hours. The input values are sampled at different points on a traffic path. A VM upload could appear in guest, switch, VPN and eero readings. Keep these views separate when estimating usage.

| Source | Data and cadence | Coverage |
| --- | --- | --- |
| eero | Last-minute throughput grouped by current eero, profile or device type. The experience table includes moves and disconnects from the last hour. | Group totals require both directions and use current assignments. Sleeping devices can disconnect normally. The newest 500 roaming events are available. |
| Managed switches | The Traffic worker polls configured switches over read-only SNMP approximately once per minute. It records port state, RX/TX, speed-based utilization, errors, discards and observed state changes. | Physical and aggregated ports can overlap. IF-MIB high-capacity octet counters are required for rates. The busier direction divided by negotiated speed gives utilization. |
| Proxmox | The worker reads cached QEMU and LXC network counters from the Virtualization plugin. Its normal background refresh is ten minutes. Visiting Virtualization can shorten the interval. | Guest counters include LAN traffic. Templates are excluded. Docker containers inside a guest share that guest's measurements. No extra Proxmox calls or credentials are needed. |
| OpenWrt | The VPN plugin reuses its existing 30-second tunnel readings. Traffic shows the 50 busiest tracked clients by connection count, distinct destination counts, protocol totals and 12 most frequent destination ports. | This is the dashboard-wide VPN tunnel across network views. Only replied, tracked connections NATed through the tunnel qualify. TCP must be established. Tunnel traffic outside this path is invisible. Port names are hints. |

The switch and guest panels appear after successful inventory reads. Expect a dash until two compatible snapshots arrive. Counter decreases, discontinuities, changed guest hosts, long gaps and guest uptime resets restart the baseline. Stale inventories and repeated snapshots contribute no extra bytes. Recorded 24-hour volumes sum valid deltas ending within the window. Gaps can undercount traffic and changes between polls can be missed. Reusing a switch ID and port index or a guest ID can combine their retained history.

The Traffic plugin writes link metrics under `traffic_link_*` with network, kind and link ID labels. The VPN plugin records `vpn_tracked_connections` by tunnel and protocol. Raw conntrack lines and destination addresses are not written to the history store. No new endpoint, route, mirror or packet capture service is needed on the monitored devices. Disable the Traffic plugin to stop its switch polling and link history worker.

### Worth checking

This panel highlights current observations only. A bandwidth spike requires at least ten samples and a recent rate of at least 5 Mbps exceeding three times that direction's hourly average. Other indicators are Wi-Fi at or below −75 dBm, three or more disconnects in the past hour for a connected client, port utilization of at least 80%, and new errors or discards. These are troubleshooting thresholds. They do not classify malicious traffic or replace an IDS.

## Client experience

No sensor is required. VictoriaMetrics supplies the percentage of recorded connection samples where the client was online during the last hour. A collection gap contributes no samples. Wired scores use that percentage directly. For Wi-Fi, the dashboard combines 40% of that percentage with 60% of the current signal score, scaled linearly from 0 at −90 dBm to 100 at −55 dBm and clamped at either end. Only currently connected clients appear. A dash indicates insufficient data.

This estimate can penalize sleeping clients. It does not measure packet loss or latency. A newly observed client may have very few samples.

## Optional passive sensors

For a software-only deployment, start on a Linux interface already carrying the traffic of interest. For example, a sensor within a Proxmox guest can inspect that guest's traffic. A sensor on an existing OpenWrt tunnel interface can observe routed IP traffic before outbound tunnel encryption or after inbound tunnel decryption, subject to capture support, available CPU and address translation. A tunnel interface may lack client MACs. The dashboard falls back to IP addresses. Use only one observation point per feed to avoid double counting.

An ordinary VM on the same virtual switch does not receive other clients' unicast traffic automatically. A virtual mirror can expand coverage to selected guest interfaces without another physical NIC. It still misses traffic that never reaches the host. Only use the physical option below for broader wired visibility.

Keep eero as gateway. Mirror both directions of the downstream switch port facing the gateway to a dedicated capture interface on a Linux VM. Use a separate management interface. Leave the capture NIC up without an IP address. Verify mirror traffic reaches the VM before diagnosing the dashboard. Clients using the gateway's own Wi-Fi and local transfers that bypass this port can be invisible. Oversubscribed mirrors can lose packets.

1. Find the selected network ID in the dashboard's network URL. Substitute that ID for `123` below. Create a private directory on the sensor host for this network, for example `/srv/traffic/123`. Grant the sensor services write access to their respective files and the dashboard read access only. Keep clocks synchronized.
2. For a separate dashboard host, make the parent directory available there through a private read-only mount or periodically replicate the two files with atomic replacement. Mount the parent directory into the dashboard container as `/traffic:ro`. For example, uncomment the volume in docker-compose.yml if the parent is `./traffic`. For a native installation set `EERO_DASHBOARD_TRAFFIC_DIR` to the absolute parent path. The expected files inside the container are `/traffic/123/applications.jsonl` and `/traffic/123/eve.json`. Either feed can run independently.
3. Rebuild the dashboard and check the timestamps on the Traffic page. The dashboard requires no packet capture privileges or inbound sensor port.

### Applications

On the sensor VM, copy [the exporter](../../scripts/traffic_sensor.py) and install [NFStream](https://www.nfstream.org/docs/api) in a dedicated Python 3.11+ environment with a compatible wheel. Run with capture permissions on the mirror interface. Replace the example interface and subnet with your own. Repeat `--lan` for additional local prefixes, including IPv6.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install nfstream
.venv/bin/python traffic_sensor.py --interface ens19 --lan 192.168.4.0/24 \
  --output /srv/traffic/123/applications.jsonl
```

Keep the exporter running under the VM's service manager. It emits a heartbeat every 30 seconds and records completed flow segments with exactly one endpoint in the specified prefixes. Segments expire after 15 seconds idle or 60 seconds active. Both directions count toward the local endpoint. Guessed classifications appear as Unknown. Encrypted tunnels may expose only the outer protocol. Names are matched against current eero MAC addresses where possible.

Check for a growing file and application rows after a known wired download. A heartbeat alone confirms the exporter process, not mirror coverage. The exporter rolls at 16 MiB with one backup.

### Intrusion alerts

Run Suricata in passive IDS mode on the same mirror with an appropriate HOME_NET, active rules and regular rule updates. Configure a dedicated [EVE JSON output](https://docs.suricata.io/en/latest/output/eve/eve-json-output.html) in the Suricata outputs list. For example, use the following entry, with periodic stats enabled globally. Ensure the service can write this path and validate the configuration with the installed Suricata version.

```yaml
- eve-log:
    enabled: yes
    filetype: regular
    filename: /srv/traffic/123/eve.json
    types:
      - alert:
          payload: no
          packet: no
      - stats:
          totals: yes
          threads: no
```

Configure log rotation on the sensor. Verify periodic stats arrive and check the sensor's capture counters and active rules independently. The page presents reported signatures and actions. It neither blocks traffic nor confirms compromise.

## Coverage and privacy

The authenticated endpoint `GET /api/traffic/{network_id}` checks network membership and reads only the last 4 MiB of each current file. It processes completed lines up to 64 KiB, excludes events older than one hour and returns at most 500 application/client pairs ranked by bytes and 100 newest alerts. Rotation, truncation and missed packets can reduce coverage. Filters apply to the displayed subset. The page indicates truncated reads, invalid records, and feeds without a valid event in three minutes. A recently updated file does not prove that every device is covered.

Treat these files as private. They contain addresses and service or signature names. The dashboard does not save raw packets or forward EVE payloads. Remove the volume and stop the external sensors to end collection. Disabling the dashboard plugin alone leaves external sensors running.
