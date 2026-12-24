<script lang="ts">
	import type { PublicTournament } from '#lib/api/types.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { Badge } from '#lib/components/ui/badge/index.ts';

	let { tournament }: { tournament: PublicTournament } = $props();

	const status = $derived.by(() => {
		const now = Date.now();
		const states = tournament.tournament_games.map((game) => game.registration_state);
		if (tournament.ends_at && Date.parse(tournament.ends_at) < now)
			return { label: m.tournament_status_ended(), style: 'text-muted-foreground' };
		if (states.includes('open'))
			return { label: m.tournament_status_open(), style: 'border-success text-success' };
		if (tournament.starts_at && Date.parse(tournament.starts_at) <= now)
			return { label: m.tournament_status_live(), style: 'border-primary text-primary' };
		if (states.includes('not_open')) return { label: m.tournament_status_upcoming(), style: '' };
		if (states.length > 0)
			return { label: m.tournament_status_closed(), style: 'text-muted-foreground' };
		return null;
	});
</script>

{#if status}<Badge variant="outline" class={status.style}>{status.label}</Badge>{/if}
