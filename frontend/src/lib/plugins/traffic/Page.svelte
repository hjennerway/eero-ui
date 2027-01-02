<script lang="ts">
	import { api, fetchWithHandling } from '$api/client';
	import type { DeviceSummary } from '$api/types';
	import { selectedNetworkId } from '$stores';
	import PageHeader from '$components/common/PageHeader.svelte';
	import Card from '$components/common/Card.svelte';
	import { formatBytes } from '#lib/utils/format-bytes.js';
	import { experience, feedLabel, type Insights } from './insights';

	let data = $state<Insights | null>(null);
	let devices = $state<DeviceSummary[]>([]);
	let error = $state('');
	let query = $state('');
	let priority = $state('all');
	$effect(() => {
		const networkId = $selectedNetworkId;
		data = null;
		devices = [];
		error = '';
		query = '';
		priority = 'all';
		if (!networkId) return;
		let active = true,
			loading = false;
		async function refresh() {
			if (loading || document.hidden || !networkId) return;
			loading = true;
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
		const byId = new Map(devices.map((d) => [d.id, label(d)]));
		return Object.entries(data?.bandwidth ?? {})
			.map(([id, r]) => ({
				name: byId.get(id) ?? id,
				...r,
				total: (r.download?.average ?? 0) + (r.upload?.average ?? 0)
			}))
			.sort((a, b) => b.total - a.total);
	});
	function rate(value?: number | null) {
		return value == null ? '—' : value.toFixed(2);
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
							{#each consumers as row}<tr>
									<td>{row.name}</td>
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
								Score / 100
							</th>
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
							</tr>{:else}<tr><td colspan="5">No connected clients to display.</td></tr>{/each}
					</tbody>
				</table>
			</div>
		</Card>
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
