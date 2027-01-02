<script lang="ts">
	import { fetchWithHandling } from '$api/client';
	import TimeSeriesChart from '$components/charts/TimeSeriesChart.svelte';
	import { seriesColor } from '#lib/charts/defaults.js';
	import Card from '$components/common/Card.svelte';
	import type { Target } from './insights';
	type Point = { x: number; y: number };
	type Series = { rx: Point[]; tx: Point[] };
	let { networkId, target, close }: { networkId: string; target: Target; close: () => void } =
		$props();
	let range = $state('1h');
	let history = $state<Series | null>(null);
	let error = $state('');
	$effect(() => {
		const path = '/traffic/' + encodeURIComponent(networkId) + '/history';
		const params = { kind: target.kind, key: target.id, window: range };
		let active = true,
			busy = false;
		history = null;
		error = '';
		async function load() {
			if (busy || document.hidden) return;
			busy = true;
			try {
				const result = await fetchWithHandling<Series>(path, { params });
				if (active) {
					history = result;
					error = '';
				}
			} catch {
				if (active) {
					history = null;
					error = 'History unavailable.';
				}
			} finally {
				busy = false;
			}
		}
		void load();
		const timer = setInterval(load, 60000);
		return () => {
			active = false;
			clearInterval(timer);
		};
	});
	const datasets = $derived(
		(['rx', 'tx'] as const).map((key, i) => ({
			label: target.kind === 'client' ? ['Download', 'Upload'][i] : ['Receive', 'Transmit'][i],
			borderColor: seriesColor(i),
			data: history?.[key] ?? [],
			maxGapMs: target.kind === 'guest' ? 720000 : 150000
		}))
	);
</script>

<Card title={target.name} meta="Throughput history · Mbps">
	{#snippet actions()}
		<select class="input" aria-label="History window" bind:value={range}>
			<option value="1h">Last hour</option><option value="6h">Last 6 hours</option><option
				value="24h"
			>
				Last 24 hours
			</option>
		</select>
		<button class="btn btn-secondary" onclick={close}>Close</button>
	{/snippet}
	{#if error}<p role="alert">{error}</p>
	{:else if history && !history.rx.length && !history.tx.length}<p>No readings in this interval.</p>
	{:else}<TimeSeriesChart
			title={target.name + ' throughput, in Mbps'}
			{datasets}
			yAxisLabel="Mbps"
			loading={!history}
		/>{/if}
</Card>
