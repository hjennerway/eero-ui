import type { DeviceSummary } from '$api/types';

export type Feed<T> = {
	status: string;
	latest: number | null;
	truncated: boolean;
	skipped: number;
	count?: number;
	rows: T[];
};
type Rate = { recent: number | null; average: number; peak: number; samples: number };
export type Insights = {
	wan_enabled: boolean;
	bandwidth: Record<string, { download?: Rate; upload?: Rate }> | null;
	availability: Record<string, number> | null;
	applications: Feed<{ name: string; client: string; mac: string; bytes: number }>;
	alerts: Feed<{
		time: number;
		severity: number;
		name: string;
		sid: number;
		source: string;
		destination: string;
		action: string;
	}>;
};

export function experience(
	device: Pick<DeviceSummary, 'connected' | 'connection_type' | 'signal_strength'>,
	uptime?: number
) {
	if (!device.connected || uptime == null) return null;
	if (device.connection_type === 'wired') return Math.round(uptime);
	const dbm = device.signal_strength;
	if (device.connection_type !== 'wireless' || dbm == null || dbm >= 0 || dbm < -120) return null;
	const signal = Math.min(100, Math.max(0, ((dbm + 90) * 100) / 35));
	return Math.round(0.6 * signal + 0.4 * uptime);
}

export function feedLabel(feed: Feed<unknown>) {
	const parts = [feed.status];
	if (feed.latest) parts.push('Last event ' + new Date(feed.latest * 1000).toLocaleString());
	if (feed.truncated) parts.push('Partial file');
	if (feed.skipped) parts.push(feed.skipped + ' invalid records');
	if (feed.count && feed.count > feed.rows.length)
		parts.push('Showing ' + feed.rows.length + ' of ' + feed.count);
	return parts.join(' · ');
}
