<script lang="ts">
	import type { PublicCompetitionMatch } from '#lib/api/types.ts';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { formatTournamentDateTime } from '#lib/time/tournament-time.ts';
	import {
		availabilityLabel,
		isWinner,
		matchStatusLabel,
		score,
		slotLabel,
		type MatchLabel
	} from './competition-formatters.ts';

	let {
		match,
		labels,
		stageLifecycleState,
		displayTimeZone
	}: {
		match: PublicCompetitionMatch;
		labels: ReadonlyMap<number, MatchLabel>;
		stageLifecycleState: string;
		displayTimeZone: string;
	} = $props();
</script>

<li class="bracket-match relative">
	<article
		class:border-primary={match.status === 'LIVE' && stageLifecycleState === 'OPEN'}
		class="rounded-xl border bg-card shadow-xs"
		aria-labelledby={`match-${match.id}-code`}
	>
		<header class="flex items-center justify-between gap-3 border-b px-3 py-2">
			<h3 id={`match-${match.id}-code`} class="font-mono-data text-xs font-semibold">
				{labels.get(match.id)?.code ?? match.code}
			</h3>
			<div class="flex items-center gap-2">
				{#if match.historical}<Badge variant="outline">{m.bracket_historical()}</Badge>{/if}
				<Badge variant={match.status === 'LIVE' ? 'default' : 'outline'}>
					{stageLifecycleState === 'CLOSED' && !['FINAL', 'NOT_REQUIRED'].includes(match.status)
						? m.bracket_frozen()
						: matchStatusLabel(match.status)}
				</Badge>
			</div>
		</header>
		<ul
			class="divide-y"
			aria-label={m.bracket_match_entrants({ code: labels.get(match.id)?.code ?? match.code })}
		>
			{#each match.slots as slot (slot.position)}
				<li
					class:font-semibold={isWinner(match, slot)}
					class="grid grid-cols-[minmax(0,1fr)_2rem] items-center gap-3 px-3 py-2 text-sm"
				>
					<span class="flex min-w-0 flex-col items-start gap-1">
						<span class="max-w-full truncate" title={slotLabel(slot, labels)}>
							{slotLabel(slot, labels)}
						</span>
						{#if slot.entry && slot.entry.status !== 'ACTIVE'}<Badge variant="outline">
								{availabilityLabel(slot.entry.status)}
							</Badge>{/if}
						{#if isWinner(match, slot)}
							<span class="sr-only"> · {m.bracket_winner()}</span>
						{/if}
					</span>
					<span class="font-mono-data text-right">{score(match, slot)}</span>
				</li>
			{/each}
		</ul>
		<footer
			class="flex flex-wrap justify-between gap-2 border-t px-3 py-2 text-xs text-muted-foreground"
		>
			<span>
				{match.effective_series_mode === 'FIXED_GAMES'
					? m.bracket_fixed_games({ count: match.effective_series_length })
					: m.bracket_best_of({ count: match.effective_series_length })}
			</span>
			{#if match.status === 'FINAL' && match.outcome === 'PLAYED' && !match.winner && match.effective_series_mode === 'FIXED_GAMES'}<Badge
					variant="secondary"
				>
					{m.bracket_draw()}
				</Badge>{/if}
			{#if match.scheduled_at}
				<time datetime={match.scheduled_at}>
					{formatTournamentDateTime(match.scheduled_at, getLocale(), displayTimeZone)}
				</time>
			{:else}
				<span>{m.bracket_schedule_tba()}</span>
			{/if}
		</footer>
	</article>
</li>
