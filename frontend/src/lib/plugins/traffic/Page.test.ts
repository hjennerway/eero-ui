import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import Page from './Page.svelte';

const mocks = vi.hoisted(() => ({ snapshot: vi.fn(), list: vi.fn() }));
vi.mock('$api/client', () => ({
	fetchWithHandling: mocks.snapshot,
	api: {
		devices: { list: mocks.list },
		metrics: { roaming: vi.fn().mockResolvedValue({ events: [] }) }
	}
}));
vi.mock('$stores', async () => {
	const { writable } = await import('svelte/store');
	return { selectedNetworkId: writable('123'), theme: writable('light') };
});
afterEach(cleanup);
const feed = { latest: null, status: 'live', skipped: 0, truncated: false, rows: [] };

it('displays port and VPN evidence, flags load and opens scoped history', async () => {
	mocks.list.mockResolvedValue([]);
	mocks.snapshot
		.mockResolvedValueOnce({
			applications: feed,
			alerts: feed,
			availability: {},
			wan_enabled: false,
			links: {
				warnings: [],
				rows: [
					{
						kind: 'port',
						name: 'LAN 1',
						parent: 'Office',
						id: 'office:1',
						time: 1000,
						values: { rx_mbps: 90, tx_mbps: 10, utilization: 90 }
					}
				]
			},
			vpn: {
				status: 'connected',
				interface: 'tun0',
				flows: {
					connections: 2,
					protocols: { tcp: 2 },
					services: { 'tcp/443': 2 },
					clients: [{ ip: '192.168.1.3', connections: 2, destinations: 1 }]
				}
			}
		})
		.mockResolvedValue({ rx: [], tx: [] });
	render(Page);
	await screen.findByText(/High port utilization/);
	expect(screen.getByText('192.168.1.3')).toBeTruthy();
	expect(screen.getByText(/tcp\/443 HTTPS/)).toBeTruthy();
	await fireEvent.click(screen.getByRole('button', { name: 'Office / LAN 1' }));
	await screen.findByText('No readings in this interval.');
	expect(mocks.snapshot).toHaveBeenLastCalledWith('/traffic/123/history', {
		params: { kind: 'port', key: 'office:1', window: '1h' }
	});
});

it('shows sampled internet rates even without sensors and keeps missing values distinct from zero', async () => {
	mocks.list.mockResolvedValue([{ nickname: 'Tablet', id: 'tab', connected: false }]);
	const missing = { ...feed, status: 'missing' };
	mocks.snapshot.mockResolvedValue({
		wan_enabled: true,
		bandwidth: {
			tab: {
				download: { recent: null, average: 2, peak: 4, samples: 3 },
				upload: { recent: 0, average: 0, peak: 0, samples: 3 }
			}
		},
		availability: {},
		applications: missing,
		alerts: missing
	});
	render(Page);
	await screen.findByText('Tablet');
	expect(screen.getByText('— / 0.00')).toBeTruthy();
	expect(screen.getByText('2.00 / 0.00')).toBeTruthy();
	expect(screen.getByText('4.00 / 0.00')).toBeTruthy();
});

it('associates clients and filters application and IDS rows independently', async () => {
	mocks.list.mockResolvedValue([
		{ nickname: 'TV', mac: 'AA', connected: true, id: 'abc', connection_type: 'wired' }
	]);
	mocks.snapshot.mockResolvedValue({
		availability: { abc: 84 },
		applications: {
			...feed,
			rows: [{ name: 'Netflix', mac: 'aa', client: '192.168.1.2', bytes: 12345 }]
		},
		alerts: {
			...feed,
			rows: [
				{
					name: 'Test rule',
					severity: 1,
					sid: 5,
					source: '192.168.1.2',
					destination: '203.0.113.3',
					time: 1700000000,
					action: 'allowed'
				}
			]
		}
	});
	render(Page);
	await screen.findByText('Netflix');
	expect(screen.getAllByText('TV')).toHaveLength(2);
	expect(screen.getByText('84%')).toBeTruthy();
	expect(mocks.snapshot).toHaveBeenCalledWith('/traffic/123');
	await fireEvent.input(screen.getByRole('searchbox'), { target: { value: 'other' } });
	expect(screen.queryByText('Netflix')).toBeNull();
	expect(screen.getByText(/Test rule/)).toBeTruthy();
	await fireEvent.change(screen.getByRole('combobox'), { target: { value: '2' } });
	expect(screen.queryByText(/Test rule/)).toBeNull();
});

it('avoids reporting a clean network when sensors are absent', async () => {
	mocks.list.mockResolvedValue([]);
	const missing = { ...feed, status: 'missing' };
	mocks.snapshot.mockResolvedValue({ availability: null, applications: missing, alerts: missing });
	render(Page);
	await screen.findByText(/Check the Suricata/);
	expect(screen.queryByText(/No alerts/)).toBeNull();
	expect(screen.getByText(/Connection history unavailable/)).toBeTruthy();
});
