<script lang="ts">
	import type {
		PublicCompetitionChangesPage,
		PublicCompetitionMatchSnapshot,
		PublicCompetitionStage
	} from '#lib/api/types.ts';
	import { Button } from '#lib/components/ui/button/index.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { formatTournamentDateTime } from '#lib/time/tournament-time.ts';
	import {
		activationLabel,
		changeLabel,
		entryNames,
		qualificationLabel,
		snapshotSummary,
		type MatchLabel
	} from './competition-formatters.ts';

	const LATEST_CHANGES = 8;

	let {
		changes,
		stages,
		labels,
		displayTimeZone,
		showAll,
		onshowall
	}: {
		changes: PublicCompetitionChangesPage;
		stages: PublicCompetitionStage[];
		labels: ReadonlyMap<number, MatchLabel>;
		displayTimeZone: string;
		showAll: boolean;
		onshowall: () => void;
	} = $props();
</script>

<section class="border-t pt-6" aria-labelledby="bracket-changes-heading">
	<h2 id="bracket-changes-heading" class="font-heading text-2xl font-semibold">
		{m.bracket_changes()}
	</h2>
	{#if changes.results.length}
		<ol class="mt-4 divide-y rounded-xl border">
			{#each showAll ? changes.results : changes.results.slice(0, LATEST_CHANGES) as change (change.revision)}
				<li id={`change-${change.revision}`} class="flex flex-col gap-2 px-4 py-3">
					<div class="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
						<span class="text-sm">{changeLabel(change, labels)}</span>
						<time class="font-mono-data text-xs text-muted-foreground" datetime={change.created_at}>
							{formatTournamentDateTime(change.created_at, getLocale(), displayTimeZone)}
						</time>
					</div>
					{#if change.kind === 'swiss_round_published' || (change.kind === 'draw_published' && change.round_number !== undefined)}
						{#if change.rematch_count}<p class="text-sm text-muted-foreground">
								{m.bracket_swiss_rematches({ count: change.rematch_count })}
							</p>{/if}
						{#if change.repeated_bye}<p class="text-sm text-muted-foreground">
								{m.bracket_swiss_repeated_bye()}
							</p>{/if}
						{#each change.automatic_results ?? [] as snapshot (snapshot.match_id)}
							<p id={`change-${change.revision}-match-${snapshot.match_id}`} class="text-sm">
								{snapshotSummary(snapshot)}
							</p>
						{/each}
					{/if}
					{#if change.swiss_impact}
						{#if change.swiss_impact.retired_round_ids.length}<p class="text-sm">
								{m.bracket_swiss_retired_rounds({
									count: change.swiss_impact.retired_round_ids.length
								})}
							</p>{/if}
						{#each change.swiss_impact.retired_match_ids as id (id)}
							{@const snapshot = change.reset_matches?.find((match) => match.match_id === id)}
							<a
								class="w-fit text-sm text-primary underline underline-offset-4"
								href={snapshot
									? `#change-${change.revision}-match-${id}`
									: `#change-${change.revision}`}
							>
								{m.bracket_swiss_historical_match({ code: snapshot?.match_code ?? `#${id}` })}
							</a>
						{/each}
					{/if}
					{#if change.kind === 'result_corrected' || change.kind.startsWith('entrant_') || change.kind.startsWith('competition_')}
						<div class="flex flex-col gap-1 text-xs text-muted-foreground">
							{#if change.before && 'match_id' in change.before}
								<p>{m.bracket_change_before({ summary: snapshotSummary(change.before) })}</p>
							{/if}
							{#if change.after && 'match_id' in change.after}
								<p>{m.bracket_change_after({ summary: snapshotSummary(change.after) })}</p>
							{/if}
							{#if change.reset_matches?.length}
								<p>
									{m.bracket_change_affected({
										codes: change.reset_matches.map((match) => match.match_code).join(', ')
									})}
								</p>
							{/if}
							{#each change.reset_matches ?? [] as snapshot (snapshot.match_id)}
								{#if change.kind.startsWith('entrant_') || change.kind.startsWith('competition_')}
									<a
										class="w-fit text-primary underline underline-offset-4"
										href={`#change-${change.revision}-match-${snapshot.match_id}`}
									>
										{m.bracket_swiss_historical_match({
											code: snapshot.match_code
										})}
									</a>
								{/if}
								<p id={`change-${change.revision}-match-${snapshot.match_id}`}>
									{snapshot.match_code}: {snapshotSummary(snapshot)}
								</p>
							{/each}
							{#each change.reset_final_changes ?? [] as reset (reset.match_id)}
								<p>
									{m.bracket_reset_change({
										code: reset.match_code,
										before: activationLabel(reset.before),
										after: activationLabel(reset.after)
									})}
								</p>
							{/each}
						</div>
					{/if}
					{#each change.match_impacts ?? [] as impact (impact.match_id)}
						<div
							id={`change-${change.revision}-impact-${impact.match_id}`}
							class="flex flex-col gap-1 text-xs text-muted-foreground"
						>
							<a
								class="w-fit text-primary underline underline-offset-4"
								href={`#change-${change.revision}-impact-${impact.match_id}`}
							>
								{impact.before.match_code}
							</a>
							{#if impact.before.match_id}<p>
									{m.bracket_change_before({
										summary: snapshotSummary(impact.before as PublicCompetitionMatchSnapshot)
									})}
								</p>{/if}
							{#if impact.after.frozen !== undefined}<p>
									{impact.after.frozen
										? m.bracket_frozen_contests()
										: m.bracket_competition_reopened()}
								</p>
							{:else if impact.after.match_id}<p>
									{m.bracket_change_after({
										summary: snapshotSummary(impact.after as PublicCompetitionMatchSnapshot)
									})}
								</p>{/if}
						</div>
					{/each}
					{#if change.retired_draws?.length}<p>
							{m.bracket_retired_draws({ count: change.retired_draws.length })}
						</p>{/if}
					{#if change.after && 'ended_at' in change.after && change.after.ended_at}<p>
							{change.after.champion?.display_name ?? m.bracket_no_champion()}
						</p>{/if}
					{#if change.ordered_entries?.length}<p class="text-sm">
							{change.ordered_entries.join(' → ')}
						</p>{/if}
					{#if change.handoff_impact?.retired_draws.length}<p class="text-sm">
							{m.bracket_retired_draws({ count: change.handoff_impact.retired_draws.length })}
						</p>
						{#each change.handoff_impact.reset_matches as snapshot (snapshot.match_id)}<p
								class="text-xs text-muted-foreground"
							>
								{m.bracket_historical()} · {snapshotSummary(snapshot)}
							</p>{/each}{/if}
					{#each change.handoff_impact?.reset_games ?? [] as voided (`${voided.draw_id}-${voided.lobby_number}-${voided.game_number}`)}<p
							class="text-xs text-muted-foreground"
						>
							{m.bracket_tft_voided_game({
								lobby: voided.lobby_number,
								game: voided.game_number
							})}
						</p>{/each}
					{#if change.group_impact}<p class="text-sm">
							{m.bracket_qualifier_change({
								before: entryNames(stages, change.group_impact.before.qualifiers),
								after: entryNames(stages, change.group_impact.after.qualifiers)
							})}
						</p>
						<p class="text-sm">
							{m.bracket_group_correction({
								group: change.group_impact.group_name,
								before: qualificationLabel(change.group_impact.before.qualification_state),
								after: qualificationLabel(change.group_impact.after.qualification_state)
							})}
						</p>
						<p class="text-sm text-muted-foreground">
							{m.bracket_tie_superseded({
								count: change.group_impact.invalidated_resolution_ids.length
							})}
						</p>
						{#each change.group_impact.historical_matches as snapshot (snapshot.match_id)}<p
								class="text-xs text-muted-foreground"
							>
								{m.bracket_historical()} · {snapshotSummary(snapshot)}
							</p>{/each}{/if}
				</li>
			{/each}
		</ol>
		{#if !showAll && changes.results.length > LATEST_CHANGES}
			<Button class="mt-4" variant="outline" onclick={onshowall}>
				{m.bracket_changes_show_all({ count: changes.results.length })}
			</Button>
		{/if}
	{:else}
		<p class="mt-3 text-sm text-muted-foreground">{m.bracket_changes_empty()}</p>
	{/if}
</section>
