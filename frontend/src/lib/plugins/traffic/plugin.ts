import type { DashboardPlugin } from '../types';
export default {
	id: 'traffic',
	label: 'Traffic',
	icon: 'activity',
	load: () => import('./Page.svelte')
} satisfies DashboardPlugin;
