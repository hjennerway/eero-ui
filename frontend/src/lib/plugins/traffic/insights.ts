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
export type Target = { kind: 'guest' | 'port' | 'client'; name: string; id: string };
export type Link = Target & {
	parent: string;
	detail: string;
	status: string;
	time: number;
	speed?: number | null;
	peak?: number | null;
	peak_rx?: number | null;
	peak_tx?: number | null;
	transitions?: number | null;
	rx_bytes?: number | null;
	tx_bytes?: number | null;
	errors?: number | null;
	discards?: number | null;
	values: Partial<
		Record<
			| 'rx_mbps'
			| 'tx_mbps'
			| 'utilization'
			| 'rx_errors'
			| 'tx_errors'
			| 'rx_discards'
			| 'tx_discards',
			number
		>
	>;
};
export const services: Record<string, string> = {
	'tcp/443': 'HTTPS',
	'udp/443': 'QUIC',
	'tcp/80': 'HTTP',
	'tcp/22': 'SSH',
	'tcp/53': 'DNS',
	'udp/53': 'DNS',
	'udp/123': 'NTP',
	'tcp/853': 'DNS over TLS',
	'tcp/993': 'IMAPS',
	'tcp/587': 'Mail submission',
	'udp/3478': 'STUN / TURN'
};
export function spike(rate?: Rate) {
	return (
		!!rate &&
		rate.samples >= 10 &&
		rate.recent != null &&
		rate.recent >= 5 &&
		rate.recent > rate.average * 3
	);
}
export type Insights = {
	links?: { rows: Link[]; warnings: string[] } | null;
	vpn?: {
		status: string;
		interface?: string;
		download?: number | null;
		upload?: number | null;
		flows?: {
			connections: number;
			protocols: Record<string, number>;
			services: Record<string, number>;
			clients: { ip: string; connections: number; destinations: number }[];
		} | null;
	} | null;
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
