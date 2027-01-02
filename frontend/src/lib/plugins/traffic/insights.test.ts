import { describe, it, expect } from 'vitest';
import { experience, feedLabel } from './insights';
describe('Traffic', () => {
	const wifi = { connected: true, connection_type: 'wireless' as const, signal_strength: -55 };
	it('combines signal and connected samples, with bounds', () => {
		expect(experience(wifi, 50)).toBe(80);
		expect(experience({ ...wifi, signal_strength: -100 }, 100)).toBe(40);
		expect(experience({ ...wifi, signal_strength: -30 }, 100)).toBe(100);
	});
	it('uses availability alone for wired clients', () => {
		expect(experience({ ...wifi, connection_type: 'wired', signal_strength: null }, 80)).toBe(80);
	});
	it('never scores missing or offline data', () => {
		expect(experience(wifi)).toBeNull();
		expect(experience({ ...wifi, connected: false }, 99)).toBeNull();
		expect(experience({ ...wifi, signal_strength: null }, 99)).toBeNull();
	});
	it('discloses partial coverage', () => {
		expect(
			feedLabel({ status: 'stale', latest: null, truncated: true, skipped: 2, rows: [] })
		).toContain('stale · Partial file · 2 invalid records');
	});
});
