<script lang="ts">
	import { api, fetchWithHandling } from '$api/client';
	import type { DeviceSummary, RoamingResponse } from '$api/types';
	import History from './History.svelte';
	import { tick } from 'svelte';
	import { SvelteMap } from 'svelte/reactivity';
	import { services } from './insights';
	import { selectedNetworkId } from '$stores';
	import PageHeader from '$components/common/PageHeader.svelte';
	import Card from '$components/common/Card.svelte';
	import { formatBytes } from '#lib/utils/format-bytes.js';
	import { experience, feedLabel, spike, type Insights, type Target } from './insights';

	let data = $state<Insights | null>(null);
	let devices = $state<DeviceSummary[]>([]);
	let error = $state('');
	let query = $state('');
	let priority = $state('all');
	let target = $state<Target | null>(null);
	let roaming = $state<RoamingResponse | null>(null);
	let group = $state<'connected_to_eero' | 'profile_name' | 'device_type'>('connected_to_eero');
	let filter = $state('');
	$effect(() => {
		const networkId = $selectedNetworkId;
		data = null;
		devices = [];
		error = '';
		query = '';
		priority = 'all';
		target = null;
		roaming = null;
		filter = '';
		if (!networkId) return;
		let active = true,
			loading = false;
		async function refresh() {
			if (loading || document.hidden || !networkId) return;
			loading = true;
			void api.metrics
				.roaming(networkId, '1h')
				.then((r) => {
					if (active) roaming = r;
				})
				.catch(() => {
					if (active) roaming = null;
				});
			const [snapshot, clients] = await Promise.allSettled([
				fetchWithHandling<Insights>('/traffic/' + encodeURIComponent(networkId)),
				api.devices.list({ networkId })
			]);
			loading = false;
			if (!active) return;
			data = snapshot.status === 'fulfilled' ? snapshot.value : null;
			devices = clients.status === 'fulfilled' ? clients.value : [];
			error = !data
				? 'Traffic data unavailable. Retrying in one minute.'
				: clients.status === 'rejected'
					? 'Client inventory unavailable.'
					: '';
		}
		void refresh();
		const timer = setInterval(refresh, 60000);
		document.addEventListener('visibilitychange', refresh);
		return () => {
			active = false;
			clearInterval(timer);
			document.removeEventListener('visibilitychange', refresh);
		};
	});

	function label(d: DeviceSummary) {
		return d.nickname || d.display_name || d.hostname || d.ip || d.mac || 'Unnamed client';
	}
	let names = $derived(
		new Map(devices.filter((d) => d.mac).map((d) => [d.mac!.toLowerCase(), label(d)]))
	);
	let clients = $derived(
		devices
			.filter((d) => d.connected)
			.map((d) => {
				const uptime = d.id ? data?.availability?.[d.id] : undefined;
				return { d, uptime, score: experience(d, uptime) };
			})
			.sort((a, b) => (a.score ?? 101) - (b.score ?? 101))
	);
	let consumers = $derived.by(() => {
		const byId = new Map(devices.map((d) => [d.id, d]));
		return Object.entries(data?.bandwidth ?? {})
			.map(([id, r]) => ({
				id,
				kind: 'client' as const,
				name: byId.has(id) ? label(byId.get(id)!) : id,
				category: byId.get(id)?.[group] || 'Unassigned',
				...r,
				total: (r.download?.average ?? 0) + (r.upload?.average ?? 0)
			}))
			.sort((a, b) => b.total - a.total);
	});
	let movements = $derived.by(() => {
		const totals = new SvelteMap<string, { move: number; disconnect: number; reconnect: number }>();
		for (const e of roaming?.events ?? []) {
			const item = totals.get(e.device_id) ?? { move: 0, disconnect: 0, reconnect: 0 };
			item[e.event_type]++;
			totals.set(e.device_id, item);
		}
		return totals;
	});
	let groups = $derived.by(() => {
		const totals = new SvelteMap<string, { count: number; down: number; up: number }>();
		for (const row of consumers) {
			if (row.download?.recent == null || row.upload?.recent == null) continue;
			const item = totals.get(row.category) ?? { count: 0, down: 0, up: 0 };
			item.count++;
			item.down += row.download.recent;
			item.up += row.upload.recent;
			totals.set(row.category, item);
		}
		return [...totals].sort((a, b) => b[1].down + b[1].up - a[1].down - a[1].up);
	});
	let observations = $derived.by(() => {
		const notes: string[] = [];
		for (const r of consumers)
			if (spike(r.download) || spike(r.upload))
				notes.push(r.name + ' · Bandwidth spike above 3× the hourly average');
		for (const { d } of clients) {
			if (d.signal_strength != null && d.signal_strength <= -75 && d.connection_type === 'wireless')
				notes.push(label(d) + ' · Weak Wi-Fi (' + d.signal_strength + ' dBm)');
			if ((movements.get(d.id ?? '')?.disconnect ?? 0) >= 3)
				notes.push(label(d) + ' · Repeated disconnects');
		}
		for (const row of data?.links?.rows ?? []) {
			const v = row.values;
			if ((v.utilization ?? 0) >= 80)
				notes.push(row.parent + ' / ' + row.name + ' · High port utilization');
			if ([v.rx_errors, v.tx_errors, v.rx_discards, v.tx_discards].some((x) => x && x > 0))
				notes.push(row.parent + ' / ' + row.name + ' · New errors or discards');
		}
		return notes;
	});
	function rate(value?: number | null) {
		return value == null ? '—' : value.toFixed(2);
	}
	async function showHistory(row: Target) {
		target = { kind: row.kind, id: row.id, name: row.name };
		await tick();
		document.getElementById('traffic-history')?.scrollIntoView?.({ block: 'nearest' });
	}
	let search = $derived(query.trim().toLowerCase());
	let apps = $derived(
		(data?.applications.rows ?? []).filter((a) =>
			[a.name, a.client, names.get(a.mac)].some((v) => v?.toLowerCase().includes(search))
		)
	);
	let alerts = $derived(
		(data?.alerts.rows ?? []).filter((a) => priority === 'all' || a.severity === Number(priority))
	);
</script>

<svelte:head><title>Traffic | Eero Dashboard</title></svelte:head>
<PageHeader title="Traffic" meta="Last hour · Refreshes every minute while visible" />
{#if error}<p role="alert">{error}</p>{/if}
{#if !$selectedNetworkId}<p>Select a network to view traffic.</p>
{:else if data}
	<div class="insights">
		{#if observations.length}
			<Card
				title="Worth checking"
				meta="Based on available samples · These indicators are not intrusion alerts"
			>
				<div class="scroll">
					<ul>
						{#each observations as note}<li>{note}</li>{/each}
					</ul>
				</div>
			</Card>
		{/if}
		{#if target}
			<div id="traffic-history">
				<History networkId={$selectedNetworkId} {target} close={() => (target = null)} />
			</div>
		{/if}
		<Card
			title="Internet usage by client"
			meta="eero · Last hour · Highest average throughput first"
		>
			{#if !data.wan_enabled}
				<p>
					Enable <code>EERO_DASHBOARD_WAN_LIVE_USAGE=true</code> to log client rates without a packet
					sensor.
				</p>
			{:else if data.bandwidth === null}<p>Rate history unavailable.</p>
			{:else if !consumers.length}<p>Waiting for the first eero bandwidth samples.</p>
			{:else}
				<p>
					Download ↓ and upload ↑ in Mbps. Averages exclude missing samples. A dash means no reading
					in that interval.
				</p>
				<div class="row">
					<input
						class="input"
						type="search"
						aria-label="Find a bandwidth client"
						placeholder="Filter clients or groups"
						bind:value={filter}
					/>
					<label>
						Group by <select aria-label="Group clients" bind:value={group}>
							<option value="connected_to_eero">Current eero</option><option value="profile_name">
								Profile
							</option><option value="device_type">Device type</option>
						</select>
					</label>
				</div>
				{#if groups.length}
					<details>
						<summary>Last-minute totals by group</summary>
						<p>
							Only clients with both readings are included. Groups reflect the current inventory.
						</p>
						<div class="scroll">
							<table>
								<thead>
									<tr><th>Group</th><th>Clients</th><th>Download Mbps</th><th>Upload Mbps</th></tr>
								</thead><tbody>
									{#each groups as [name, g]}<tr>
											<td>{name}</td><td>{g.count}</td><td>{rate(g.down)}</td><td>{rate(g.up)}</td>
										</tr>{/each}
								</tbody>
							</table>
						</div>
					</details>{/if}
				<div class="scroll">
					<table>
						<thead>
							<tr>
								<th>Client</th><th>Last minute ↓ / ↑</th><th>Average ↓ / ↑</th><th>
									Peak ↓ / ↑
								</th><th>Samples</th>
							</tr>
						</thead>
						<tbody>
							{#each consumers.filter((r) => (r.name + ' ' + r.category)
									.toLowerCase()
									.includes(filter.toLowerCase().trim())) as row}<tr>
									<td>
										<button class="history" onclick={() => showHistory(row)}>{row.name}</button><br
										/><small>{row.category}</small>
									</td>
									<td>{rate(row.download?.recent)} / {rate(row.upload?.recent)}</td>
									<td>{rate(row.download?.average)} / {rate(row.upload?.average)}</td>
									<td>{rate(row.download?.peak)} / {rate(row.upload?.peak)}</td>
									<td>{row.download?.samples ?? row.upload?.samples}</td>
								</tr>{/each}
						</tbody>
					</table>
				</div>
			{/if}
		</Card>
		<Card title="Client experience" meta="Connected clients · Lowest scores first">
			{#if !roaming}<p>Roaming history unavailable.</p>{:else if roaming.truncated}<p>
					Movement counts cover the newest {roaming.events.length} events.
				</p>{/if}
			<p>
				Wi-Fi scores combine current signal (60%) and the share of connected samples over the last
				hour (40%). Wired scores use connected samples alone. Sleep can lower a score. Missing
				readings show a dash.
			</p>
			{#if data.availability === null}<p>Connection history unavailable.</p>{/if}
			<div class="scroll">
				<table>
					<thead>
						<tr>
							<th>Client</th><th>Access point</th><th>Signal</th><th>Connected</th><th>
								Moves / disconnects
							</th><th> Score / 100 </th>
						</tr>
					</thead>
					<tbody>
						{#each clients as c}<tr>
								<td>{label(c.d)}</td><td>{c.d.connected_to_eero ?? '—'}</td>
								<td>
									{c.d.connection_type === 'wired'
										? 'Wired'
										: c.d.signal_strength == null
											? '—'
											: c.d.signal_strength + ' dBm'}
								</td>
								<td>{c.uptime == null ? '—' : c.uptime + '%'}</td>
								<td>
									{roaming
										? (movements.get(c.d.id ?? '')?.move ?? 0) +
											' / ' +
											(movements.get(c.d.id ?? '')?.disconnect ?? 0)
										: '—'}
								</td>
								<td>
									{#if c.score != null}<meter
											min="0"
											max="100"
											low="60"
											high="80"
											optimum="100"
											value={c.score}
											aria-label={label(c.d) + ' experience'}
										></meter>
										{c.score}{:else}—{/if}
								</td>
							</tr>{:else}<tr><td colspan="6">No connected clients to display.</td></tr>{/each}
					</tbody>
				</table>
			</div>
		</Card>
		{#each data.links?.warnings ?? [] as warning}<p role="status">{warning}</p>{/each}
		{#each ['port', 'guest'] as kind}
			{#if data.links?.rows.some((r) => r.kind === kind)}
				<Card
					title={kind === 'port' ? 'Managed switch ports' : 'Proxmox guests'}
					meta="Receive / transmit · Mbps · Select a name for history"
				>
					<p>
						{kind === 'port'
							? 'Load uses the busier direction. Errors and discards are changes since the previous poll. Aggregated and physical ports can overlap.'
							: 'QEMU and LXC rates include local traffic. Calculated between inventory refreshes, normally ten minutes apart.'}
						Missing counters and new baselines show a dash.
					</p>
					<div class="scroll">
						<table>
							<thead>
								<tr>
									<th>{kind === 'port' ? 'Switch / port' : 'Node / guest'}</th><th>State</th><th>
										Latest RX / TX
									</th><th>24h peak RX / TX</th><th>24h recorded RX / TX</th>
									{#if kind === 'port'}<th>Speed</th><th>Load / 24h peak</th><th>
											Errors RX / TX
										</th><th>Discards RX / TX</th><th>24h errors / discards</th>{/if}
									<th>24h state changes</th><th>Observed</th>
								</tr>
							</thead>
							<tbody>
								{#each data.links.rows.filter((r) => r.kind === kind) as row}
									<tr>
										<td>
											<button class="history" onclick={() => showHistory(row)}>
												{row.parent} / {row.name}
											</button><br /><small>{row.detail} · {row.id}</small>
										</td>
										<td>{row.status}</td><td>
											{rate(row.values.rx_mbps)} / {rate(row.values.tx_mbps)}
										</td>
										<td>{rate(row.peak_rx)} / {rate(row.peak_tx)}</td>
										<td>{formatBytes(row.rx_bytes)} / {formatBytes(row.tx_bytes)}</td>
										{#if kind === 'port'}
											<td>{row.speed ?? '—'}</td><td>
												{row.values.utilization == null
													? '—'
													: row.values.utilization.toFixed(1) + '%'} / {row.peak == null
													? '—'
													: row.peak.toFixed(1) + '%'}
											</td>
											<td>{row.values.rx_errors ?? '—'} / {row.values.tx_errors ?? '—'}</td>
											<td>{row.values.rx_discards ?? '—'} / {row.values.tx_discards ?? '—'}</td>
											<td>{row.errors ?? '—'} / {row.discards ?? '—'}</td>
										{/if}
										<td>{row.transitions ?? '—'}</td><td>
											{new Date(row.time * 1000).toLocaleTimeString()}
										</td>
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
				</Card>
			{/if}
		{/each}
		{#if data.vpn}
			<Card title="OpenWrt VPN" meta={'Dashboard-wide tunnel · ' + data.vpn.status}>
				<p>
					This tunnel is shared across network views. Counts include replied connections tracked
					through tunnel NAT. Ports indicate services, not verified applications.
				</p>
				{#if data.vpn.flows}
					<p>
						{data.vpn.interface} · {rate(data.vpn.download)} Mbps ↓ · {rate(data.vpn.upload)} Mbps ↑ ·
						{data.vpn.flows.connections} connections
					</p>
					<div class="row">
						{#each Object.entries(data.vpn.flows.protocols) as [p, n]}<strong>
								{p.toUpperCase()} · {n}
							</strong>{/each}
					</div>
					<div class="scroll">
						<table>
							<thead>
								<tr>
									<th>Client IP</th><th>Tracked connections</th><th>Distinct destinations</th>
								</tr>
							</thead>
							<tbody>
								{#each data.vpn.flows.clients as client}<tr>
										<td>{client.ip}</td><td>{client.connections}</td><td>{client.destinations}</td>
									</tr>{/each}
							</tbody>
						</table>
					</div>
					<p>Most common destination ports</p>
					<div class="row">
						{#each Object.entries(data.vpn.flows.services) as [port, n]}<span>
								{port}
								{services[port] ?? ''} · {n}
							</span>{:else}No destination port data.{/each}
					</div>
				{:else}<p>No current tunnel connection data.</p>{/if}
			</Card>
		{/if}
		<Card title="Applications" meta={feedLabel(data.applications)}>
			<p>
				Observed flows only. Traffic that bypasses the mirror is excluded. Generic protocols and
				unknown traffic may include encrypted apps.
			</p>
			{#if data.applications.rows.length}
				<input
					class="input"
					type="search"
					aria-label="Filter applications by name, client or IP"
					placeholder="Search applications, clients or IPs"
					bind:value={query}
				/>
				<div class="scroll">
					<table>
						<thead>
							<tr><th>Application or protocol</th><th>Client</th><th>Observed traffic</th></tr>
						</thead>
						<tbody>
							{#each apps as a}<tr>
									<td>{a.name}</td><td>{names.get(a.mac) ?? a.client}</td><td>
										{formatBytes(a.bytes)}
									</td>
								</tr>
							{:else}<tr><td colspan="3">No matching applications.</td></tr>{/each}
						</tbody>
					</table>
				</div>
			{:else if data.applications.status === 'live'}<p>
					No completed flows in the observed window.
				</p>
			{:else}<p>
					Connect the NFStream sensor by mounting applications.jsonl for this network.
				</p>{/if}
		</Card>

		<Card title="Intrusion alerts" meta={feedLabel(data.alerts)}>
			<p>Suricata detections require review. A passive mirror cannot block traffic.</p>
			{#if data.alerts.rows.length}
				<label>
					Priority <select bind:value={priority}>
						<option value="all">All priorities</option><option value="1">1 · High</option><option
							value="2"
						>
							2 · Medium
						</option><option value="3">3 · Low</option>
					</select>
				</label>
				<div class="scroll">
					<table>
						<thead>
							<tr>
								<th>Time</th><th>Priority</th><th>Signature</th><th>Source → destination</th><th>
									Action
								</th>
							</tr>
						</thead>
						<tbody>
							{#each alerts as a}<tr>
									<td>{new Date(a.time * 1000).toLocaleTimeString()}</td><td
										class={{ high: a.severity === 1 }}
									>
										{a.severity}
									</td><td>{a.name} · #{a.sid}</td><td>{a.source} → {a.destination}</td><td>
										{a.action}
									</td>
								</tr>
							{:else}<tr><td colspan="5">No matching alerts.</td></tr>{/each}
						</tbody>
					</table>
				</div>
			{:else if data.alerts.status === 'live'}<p>No alerts in the observed window.</p>
			{:else}<p>
					Check the Suricata eve.json feed and enable alert and stats events for this network.
				</p>{/if}
		</Card>
	</div>
{:else if !error}<p role="status">Loading traffic…</p>{/if}

<style>
	.history {
		cursor: pointer;
		text-decoration: underline;
		text-underline-offset: 3px;
		font: inherit;
		color: inherit;
		background: none;
		border: 0;
		text-align: left;
		padding: 0;
	}
	.row {
		display: flex;
		gap: var(--space-3);
		align-items: center;
		flex-wrap: wrap;
		margin-bottom: var(--space-3);
	}
	small {
		color: var(--color-text-secondary);
	}
	summary {
		cursor: pointer;
	}
	.insights {
		display: grid;
		gap: var(--space-4);
		grid-template-columns: minmax(0, 1fr);
	}
	.scroll {
		overflow: auto;
		max-height: 26rem;
		margin-top: var(--space-3);
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: var(--text-sm);
	}
	th,
	td {
		text-align: left;
		padding: var(--space-3);
		border-bottom: 1px solid var(--color-border-muted);
	}
	td:last-child {
		white-space: nowrap;
	}
	p {
		color: var(--color-text-secondary);
		font-size: var(--text-sm);
		margin-bottom: var(--space-3);
	}
	.high,
	[role='alert'] {
		color: var(--color-danger);
	}
	input {
		max-width: 26rem;
	}
	select {
		font: inherit;
		color: inherit;
		background: var(--color-surface);
		padding: var(--space-1);
	}
</style>
