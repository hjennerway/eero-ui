import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import Page from './Page.svelte';

const mocks = vi.hoisted(() => ({ snapshot: vi.fn(), list: vi.fn() }));
vi.mock('$api/client', () => ({
	fetchWithHandling: mocks.snapshot,
	api: { devices: { list: mocks.list } }
}));
vi.mock('$stores', async () => {
	const { writable } = await import('svelte/store');
	return { selectedNetworkId: writable('123') };
});
afterEach(cleanup);
const feed = { latest: null, status: 'live', skipped: 0, truncated: false, rows: [] };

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
