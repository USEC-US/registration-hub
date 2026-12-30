<script lang="ts">
	import type { PublicCompetitionRound, PublicCompetitionStage } from '#lib/api/types.ts';
	import * as Alert from '#lib/components/ui/alert/index.ts';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import * as Field from '#lib/components/ui/field/index.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { scrollFade } from '#lib/scroll-fade.ts';
	import {
		availabilityLabel,
		qualificationLabel,
		roundLabel,
		ruleLabel,
		type MatchLabel
	} from './competition-formatters.ts';
	import MatchCard from './MatchCard.svelte';

	let {
		stage,
		groupId,
		roundId,
		hydrated,
		labels,
		displayTimeZone,
		ongroupchange,
		onroundchange
	}: {
		stage: PublicCompetitionStage;
		groupId: string;
		roundId: string;
		hydrated: boolean;
		labels: ReadonlyMap<number, MatchLabel>;
		displayTimeZone: string;
		ongroupchange: (id: string) => void;
		onroundchange: (id: string) => void;
	} = $props();
</script>

{#snippet roundSelector(
	rounds: PublicCompetitionRound[],
	selectedRound: PublicCompetitionRound | undefined
)}
	<Field.Field>
		<Field.FieldLabel for="round-select">{m.bracket_round_selection()}</Field.FieldLabel>
		<select
			id="round-select"
			aria-label={m.bracket_round_selection()}
			disabled={!hydrated}
			value={String(selectedRound?.id ?? '')}
			onchange={(event) => {
				onroundchange(event.currentTarget.value);
			}}
			class="w-full rounded-md border bg-background px-3 py-2 sm:max-w-sm"
		>
			{#each rounds as item (item.id)}<option value={String(item.id)}>
					{item.section === 'TIEBREAK' ? m.bracket_extra_contests() + ' · ' : ''}{roundLabel(
						item
					)}{item.matches.some((match) => match.historical) ? ' · ' + m.bracket_historical() : ''}
				</option>{/each}
		</select>
	</Field.Field>
{/snippet}

{#snippet roundPairings(round: PublicCompetitionRound)}
	<section class="flex flex-col gap-3">
		<h3 class="font-semibold">
			{round.section === 'TIEBREAK' ? m.bracket_extra_contests() + ' · ' : ''}{roundLabel(round)}
		</h3>
		{#if round.resting_entry}<p class="text-sm text-muted-foreground">
				{m.bracket_rest({ name: round.resting_entry.display_name })}
			</p>{/if}
		<ol class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
			{#each round.matches as match (match.id)}
				<MatchCard {match} {labels} stageLifecycleState={stage.lifecycle_state} {displayTimeZone} />
			{/each}
		</ol>
	</section>
{/snippet}

{#if (stage.format === 'SWISS_FIXED' || stage.format === 'SWISS_THRESHOLD') && stage.swiss_rules}
	{@const rules = stage.swiss_rules}
	{@const threshold = stage.format === 'SWISS_THRESHOLD'}
	{@const selectedRound =
		stage.rounds.find((round) => String(round.id) === roundId) ?? stage.rounds.at(-1)}
	{@const currentRound = Math.max(
		0,
		...stage.rounds.filter((round) => round.section === 'NORMAL').map((round) => round.number)
	)}
	<section class="flex flex-col gap-3" aria-labelledby="swiss-rules-heading">
		<h2 id="swiss-rules-heading" class="font-heading text-2xl font-semibold">
			{m.bracket_rules()}
		</h2>
		{#if threshold}
			<p>
				{m.bracket_swiss_threshold_rules({
					wins: rules.win_target ?? '',
					losses: rules.loss_limit ?? ''
				})}
			</p>
			<p class="text-sm text-muted-foreground">{m.bracket_swiss_threshold_help()}</p>
		{:else}
			<p>
				{rules.round_policy === 'AUTOMATIC'
					? m.bracket_swiss_automatic()
					: m.bracket_swiss_custom()}
			</p>
			<p>
				{m.bracket_match_points({
					win: rules.win_points,
					draw: rules.draw_points,
					loss: rules.loss_points
				})}
			</p>
			<p>
				{rules.tiebreaks.length
					? rules.tiebreaks.map(ruleLabel).join(' → ')
					: m.bracket_no_tiebreaks()}
			</p>
			<p class="text-sm text-muted-foreground">{m.bracket_swiss_fixed_help()}</p>
		{/if}
		{#if rules.round_limit !== null}<p>
				{m.bracket_swiss_current_round({ current: currentRound, limit: rules.round_limit })}
			</p>{/if}
	</section>
	{#if stage.status === 'COMPLETE'}<Alert.Root>
			<Alert.Title>{m.bracket_swiss_complete()}</Alert.Title>
			<Alert.Description>{m.bracket_qualification_resolved()}</Alert.Description>
		</Alert.Root>{/if}
	<section class="flex min-w-0 flex-col gap-4" aria-labelledby="swiss-standings-heading">
		<h2 id="swiss-standings-heading" class="font-heading text-2xl font-semibold">
			{m.bracket_standings()}
		</h2>
		<!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard access to a wide standings table) -->
		<div
			class="cw-bracket-scroll max-w-full overflow-x-auto rounded-xl border"
			{@attach scrollFade}
			role="region"
			aria-labelledby="swiss-standings-heading"
			tabindex="0"
		>
			<table class="w-full text-left text-sm whitespace-nowrap">
				<caption class="sr-only">{stage.name} · {m.bracket_standings()}</caption>
				<thead class="border-b bg-muted/30">
					<tr>
						<th scope="col" class="px-4 py-3">{m.bracket_rank()}</th>
						<th scope="col" class="px-4 py-3">{m.bracket_entrant()}</th>
						{#if !threshold}<th scope="col" class="px-4 py-3">{m.bracket_played()}</th>{/if}
						<th scope="col" class="px-4 py-3">{m.bracket_wins()}</th>
						{#if !threshold && stage.series_mode === 'FIXED_GAMES'}<th
								scope="col"
								class="px-4 py-3"
							>
								{m.bracket_draws()}
							</th>{/if}
						<th scope="col" class="px-4 py-3">{m.bracket_losses()}</th>
						{#if !threshold}
							<th scope="col" class="px-4 py-3">{m.bracket_points()}</th>
							<th scope="col" class="px-4 py-3">{m.bracket_opponent_points()}</th>
							{#if rules.tiebreaks.includes('GAME_DIFFERENCE')}<th scope="col" class="px-4 py-3">
									{m.bracket_game_difference()}
								</th>{/if}
							{#if rules.tiebreaks.includes('GAMES_WON')}<th scope="col" class="px-4 py-3">
									{m.bracket_games_won()}
								</th>{/if}
						{/if}
						<th scope="col" class="px-4 py-3">{m.bracket_swiss_byes()}</th>
						{#if threshold}<th scope="col" class="px-4 py-3">
								{m.bracket_qualification()}
							</th>{/if}
					</tr>
				</thead>
				<tbody>
					{#each stage.swiss_standings as row (row.entry.id)}<tr class="border-b last:border-0">
							<td class="font-mono-data px-4 py-3">{row.rank}</td><th scope="row" class="px-4 py-3">
								{row.entry.display_name}
								<Badge variant="outline">{availabilityLabel(row.entry.status)}</Badge>
							</th>
							{#if !threshold}<td class="px-4 py-3">{row.played}</td>{/if}
							<td class="px-4 py-3">{row.wins}</td>
							{#if !threshold && stage.series_mode === 'FIXED_GAMES'}<td class="px-4 py-3">
									{row.draws}
								</td>{/if}
							<td class="px-4 py-3">{row.losses}</td>
							{#if !threshold}
								<td class="font-mono-data px-4 py-3">{row.points}</td><td
									class="font-mono-data px-4 py-3"
								>
									{row.opponent_points}
								</td>
								{#if rules.tiebreaks.includes('GAME_DIFFERENCE')}<td class="px-4 py-3">
										{row.game_difference}
									</td>{/if}
								{#if rules.tiebreaks.includes('GAMES_WON')}<td class="px-4 py-3">
										{row.games_won}
									</td>{/if}
							{/if}
							<td class="px-4 py-3">{row.bye_count}</td>
							{#if threshold}<td class="px-4 py-3">
									<Badge variant="outline">{qualificationLabel(row.status)}</Badge>
								</td>{/if}
						</tr>{/each}
				</tbody>
			</table>
		</div>
	</section>
	<section class="flex min-w-0 flex-col gap-4" aria-labelledby="swiss-rounds-heading">
		<h2 id="swiss-rounds-heading" class="font-heading text-2xl font-semibold">
			{m.bracket_swiss_pairings()}
		</h2>
		{#if stage.rounds.length}
			<Field.FieldGroup>{@render roundSelector(stage.rounds, selectedRound)}</Field.FieldGroup>
			{#if selectedRound}{@render roundPairings(selectedRound)}{/if}
		{/if}
	</section>
{:else if stage.format === 'ROUND_ROBIN' && stage.round_robin_rules}
	{@const rules = stage.round_robin_rules}
	{@const group = stage.groups.find((g) => String(g.id) === groupId) ?? stage.groups[0]}
	{@const groupRounds = stage.rounds.filter((r) => r.group_id === group?.id)}
	{@const selectedRound = groupRounds.find((r) => String(r.id) === roundId) ?? groupRounds[0]}
	<section aria-labelledby="group-rules-heading" class="flex flex-col gap-3">
		<h2 id="group-rules-heading" class="font-heading text-2xl font-semibold">
			{m.bracket_rules()}
		</h2>
		<p>
			{m.bracket_meetings({ count: rules.meetings })} · {m.bracket_match_points({
				win: rules.win_points,
				draw: rules.draw_points,
				loss: rules.loss_points
			})}
		</p>
		<p>
			{rules.tiebreaks.length
				? rules.tiebreaks.map(ruleLabel).join(' → ')
				: m.bracket_no_tiebreaks()}
		</p>
		<p class="text-sm text-muted-foreground">{m.bracket_rules_help()}</p>
	</section>
	{#if stage.status === 'COMPLETE'}<Alert.Root>
			<Alert.Title>{m.bracket_group_complete()}</Alert.Title><Alert.Description>
				{m.bracket_qualification_resolved()}
			</Alert.Description>
		</Alert.Root>{/if}
	<Field.FieldGroup>
		<Field.Field>
			<Field.FieldLabel for="group-select">{m.bracket_group()}</Field.FieldLabel>
			<select
				id="group-select"
				disabled={!hydrated}
				value={String(group?.id ?? '')}
				onchange={(event) => {
					ongroupchange(event.currentTarget.value);
				}}
				class="w-full rounded-md border bg-background px-3 py-2 sm:max-w-sm"
				aria-label={m.bracket_group()}
			>
				{#each stage.groups as item (item.id)}<option value={String(item.id)}>
						{item.name} · {m.bracket_entries({ count: item.entries.length })}
					</option>{/each}
			</select>
		</Field.Field>
	</Field.FieldGroup>
	{#if group}
		<section class="flex min-w-0 flex-col gap-4" aria-labelledby="group-standings-heading">
			<h2 id="group-standings-heading" class="font-heading text-2xl font-semibold">
				{group.name} · {m.bracket_standings()}
			</h2>
			<div class="flex flex-wrap gap-3">
				<Badge variant="outline">{qualificationLabel(group.qualification_state)}</Badge><span>
					{m.bracket_qualifying_places({ count: group.qualifying_places })}
				</span>
			</div>
			<p class="text-sm text-muted-foreground">{m.bracket_provisional_help()}</p>
			<!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard access to a wide standings table) -->
			<div
				class="max-w-full overflow-x-auto rounded-xl border"
				role="region"
				aria-label={m.bracket_standings()}
				tabindex="0"
			>
				<table class="w-full text-left text-sm whitespace-nowrap">
					<caption class="sr-only">{group.name} · {m.bracket_standings()}</caption>
					<thead class="border-b bg-muted/30">
						<tr>
							{#each [m.bracket_rank(), m.bracket_entrant(), m.bracket_played(), m.bracket_wins(), m.bracket_draws(), m.bracket_losses(), m.bracket_points(), m.bracket_games_won(), m.bracket_game_difference(), m.bracket_qualification()] as label (label)}<th
									scope="col"
									class="px-4 py-3"
								>
									{label}
								</th>{/each}
						</tr>
					</thead>
					<tbody>
						{#each group.standings as row (row.entry.id)}<tr class="border-b last:border-0">
								<td class="font-mono-data px-4 py-3">{row.rank}</td><th
									scope="row"
									class="px-4 py-3"
								>
									{row.entry.display_name}
									<Badge variant="outline">{availabilityLabel(row.entry.status)}</Badge>
								</th><td class="px-4 py-3">{row.played}</td><td class="px-4 py-3">
									{row.wins}
								</td><td class="px-4 py-3">{row.draws}</td><td class="px-4 py-3">
									{row.losses}
								</td><td class="font-mono-data px-4 py-3">{row.points}</td><td class="px-4 py-3">
									{row.games_won}
								</td><td class="px-4 py-3">{row.game_difference}</td><td class="px-4 py-3">
									<Badge variant="outline">{qualificationLabel(row.qualification)}</Badge>
								</td>
							</tr>{/each}
					</tbody>
				</table>
			</div>
			{#if group.qualifiers.length}<p>
					{m.bracket_qualifiers({
						names: group.qualifiers.map((entry) => entry.display_name).join(', ')
					})}
				</p>{/if}
			{#if group.tie_resolutions.length}<p class="text-sm text-muted-foreground">
					{m.bracket_extra_rules()}
				</p>
				<h3 class="font-semibold">{m.bracket_tie_history()}</h3>
				<ul class="flex flex-col gap-3">
					{#each group.tie_resolutions as tie (tie.id)}<li>
							<Badge variant="outline">
								{tie.method === 'MANUAL'
									? m.bracket_organizer_decision()
									: m.bracket_extra_contests()}
							</Badge> · {qualificationLabel(tie.state)}
							<p class="text-sm text-muted-foreground">
								{tie.tied_entries.map((e) => e.display_name).join(', ')}
							</p>
							{#if tie.ordered_entries.length}<p>
									{tie.ordered_entries.map((e) => e.display_name).join(' → ')}
								</p>{/if}
						</li>{/each}
				</ul>{/if}
		</section>
		<section class="flex flex-col gap-6" aria-labelledby="group-rounds-heading">
			<h2 id="group-rounds-heading" class="font-heading text-2xl font-semibold">
				{m.bracket_rounds()}
			</h2>
			{@render roundSelector(groupRounds, selectedRound)}
			{#if selectedRound}{@render roundPairings(selectedRound)}{/if}
		</section>
	{/if}
{/if}
