<script lang="ts">
	import type { PublicCompetitionEntry, PublicCompetitionStage } from '#lib/api/types.ts';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { scrollFade } from '#lib/scroll-fade.ts';

	let { stage }: { stage: PublicCompetitionStage } = $props();

	const rules = $derived(stage.tft_rules);
	const gameIndexes = $derived(Array.from({ length: rules?.game_count ?? 0 }, (_, index) => index));
	const qualifiers = $derived(stage.qualification?.qualifiers ?? []);

	function statusLabel(status: string): string {
		switch (status) {
			case 'QUALIFIED':
				return m.bracket_qualified();
			case 'ELIMINATED':
				return m.bracket_swiss_eliminated();
			case 'WITHDRAWN':
				return m.bracket_withdrawn();
			case 'DISQUALIFIED':
				return m.bracket_disqualified();
			default:
				return m.bracket_swiss_active();
		}
	}

	// An active entrant whose seat was vacated was moved to another lobby.
	function seatLabel(entry: PublicCompetitionEntry, vacated: boolean): string | null {
		if (entry.status !== 'ACTIVE') return statusLabel(entry.status);
		return vacated ? m.bracket_tft_moved() : null;
	}

	function missingTopNote(missingTop: number): string | null {
		if (missingTop === 1) return m.bracket_tft_no_first();
		return missingTop >= 2 ? m.bracket_tft_no_top_two() : null;
	}
</script>

{#if stage.champion || stage.completed_without_champion}
	<section
		class="rounded-xl border border-primary/40 bg-primary/5 p-5"
		aria-labelledby="tft-champion-heading"
	>
		<h2 id="tft-champion-heading" class="text-sm font-semibold text-primary">
			{m.bracket_champion()}
		</h2>
		<p class="mt-2 font-heading text-2xl font-semibold">
			{stage.champion?.display_name ?? m.bracket_no_champion()}
		</p>
	</section>
{/if}

<section class="flex min-w-0 flex-col gap-4" aria-labelledby="tft-standings-heading">
	<h2 id="tft-standings-heading" class="font-heading text-2xl font-semibold">
		{m.bracket_standings()}
	</h2>
	{#if qualifiers.length}<p>
			{m.bracket_qualifiers({ names: qualifiers.map((entry) => entry.display_name).join(', ') })}
		</p>{/if}
	<!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard access to a wide standings table) -->
	<div
		class="cw-bracket-scroll max-w-full overflow-x-auto rounded-xl border"
		{@attach scrollFade}
		role="region"
		aria-labelledby="tft-standings-heading"
		tabindex="0"
	>
		<table class="w-full text-left text-sm whitespace-nowrap">
			<caption class="sr-only">{stage.name} · {m.bracket_standings()}</caption>
			<thead class="border-b bg-muted/30">
				<tr>
					<th scope="col" class="px-4 py-3">{m.bracket_rank()}</th>
					<th scope="col" class="px-4 py-3">{m.bracket_tft_player()}</th>
					{#if rules?.carry_points}
						<th scope="col" class="px-4 py-3">{m.bracket_tft_stage_points()}</th>
						<th scope="col" class="px-4 py-3">{m.bracket_tft_carried()}</th>
						<th scope="col" class="px-4 py-3">{m.bracket_tft_total()}</th>
					{:else}
						<th scope="col" class="px-4 py-3">{m.bracket_points()}</th>
					{/if}
					<th scope="col" class="px-4 py-3">{m.bracket_tft_firsts()}</th>
					<th scope="col" class="px-4 py-3">{m.bracket_tft_top_fours()}</th>
					{#each gameIndexes as index (index)}
						<th scope="col" class="px-4 py-3">{m.bracket_tft_game({ number: index + 1 })}</th>
					{/each}
					<th scope="col" class="px-4 py-3">{m.bracket_tft_status()}</th>
				</tr>
			</thead>
			<tbody>
				{#each stage.tft_standings as row (row.entry.id)}<tr class="border-b last:border-0">
						<td class="font-mono-data px-4 py-3">{row.rank}</td>
						<th scope="row" class="px-4 py-3 font-normal">{row.entry.display_name}</th>
						{#if rules?.carry_points}
							<td class="font-mono-data px-4 py-3">{row.stage_points}</td>
							<td class="font-mono-data px-4 py-3">{row.carried_points}</td>
						{/if}
						<td class="font-mono-data px-4 py-3">{row.points}</td>
						<td class="px-4 py-3">{row.firsts}</td>
						<td class="px-4 py-3">{row.top_fours}</td>
						{#each gameIndexes as index (index)}
							<td class="px-4 py-3">{row.placements[index] ?? '—'}</td>
						{/each}
						<td class="px-4 py-3">
							<Badge variant={row.status === 'QUALIFIED' ? 'default' : 'outline'}>
								{statusLabel(row.status)}
							</Badge>
							{#if row.checkmate_game}
								<Badge>{m.bracket_tft_checkmate_win({ game: row.checkmate_game })}</Badge>
							{:else if row.checked}
								<Badge variant="secondary">{m.bracket_tft_checked()}</Badge>
							{/if}
						</td>
					</tr>{/each}
			</tbody>
		</table>
	</div>
	{#if rules}<p class="text-sm text-muted-foreground">
			{rules.tiebreak_preset === 'RIOT'
				? m.bracket_tft_tiebreak_riot()
				: m.bracket_tft_tiebreak_simple()}
		</p>
		{#if rules.checkmate_threshold !== null}<p class="text-sm text-muted-foreground">
				{m.bracket_tft_checkmate_rule({
					threshold: rules.checkmate_threshold,
					games: rules.game_count
				})}
			</p>{/if}{/if}
</section>

<section class="flex min-w-0 flex-col gap-6" aria-labelledby="tft-lobbies-heading">
	<h2 id="tft-lobbies-heading" class="font-heading text-2xl font-semibold">
		{m.bracket_tft_lobbies()}
	</h2>
	{#each stage.tft_rotations as rotation (rotation.number)}
		<section
			class="flex flex-col gap-4"
			aria-labelledby={`tft-rotation-${rotation.number}-heading`}
		>
			<h3 id={`tft-rotation-${rotation.number}-heading`} class="text-lg font-semibold">
				{m.bracket_tft_rotation({
					number: rotation.number,
					first: rotation.first_game,
					last: rotation.last_game
				})}
			</h3>
			<div class="grid gap-4 lg:grid-cols-2">
				{#each rotation.lobbies as lobby (lobby.number)}
					{@const headingId = `tft-lobby-${rotation.number}-${lobby.number}-heading`}
					{@const note = missingTopNote(lobby.missing_top)}
					<section class="flex min-w-0 flex-col gap-2" aria-labelledby={headingId}>
						<h4 id={headingId} class="font-semibold">
							{m.bracket_tft_lobby({ number: lobby.number })}
						</h4>
						{#if note}<p class="text-sm text-muted-foreground">{note}</p>{/if}
						<!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard access to a wide lobby table) -->
						<div
							class="cw-bracket-scroll max-w-full overflow-x-auto rounded-xl border"
							{@attach scrollFade}
							role="region"
							aria-labelledby={headingId}
							tabindex="0"
						>
							<table class="w-full text-left text-sm whitespace-nowrap">
								<thead class="border-b bg-muted/30">
									<tr>
										<th scope="col" class="px-3 py-2">{m.bracket_tft_seed()}</th>
										<th scope="col" class="px-3 py-2">{m.bracket_tft_player()}</th>
										<th scope="col" class="px-3 py-2">{m.bracket_tft_standing()}</th>
										{#each lobby.games as game (game.number)}
											<th scope="col" class="px-3 py-2">
												{m.bracket_tft_game({ number: game.number })}
											</th>
										{/each}
									</tr>
								</thead>
								<tbody>
									{#each lobby.seats as seat, index (`${seat.entry.id}-${index}`)}
										{@const label = seatLabel(seat.entry, seat.vacated)}
										<tr class="border-b last:border-0">
											<td class="font-mono-data px-3 py-2">{seat.seed}</td>
											<th scope="row" class="px-3 py-2 font-normal">
												{seat.entry.display_name}
												{#if label}<Badge variant="outline">{label}</Badge>{/if}
											</th>
											<td class="font-mono-data px-3 py-2">{seat.standing}</td>
											{#each lobby.games as game (game.number)}
												{@const result = game.placements.find((p) => p.entry_id === seat.entry.id)}
												<td class="px-3 py-2">
													{result
														? m.bracket_tft_game_result({
																place: result.recorded,
																points: result.points
															})
														: '—'}
												</td>
											{/each}
										</tr>
									{/each}
								</tbody>
							</table>
						</div>
					</section>
				{/each}
			</div>
		</section>
	{:else}
		<p class="text-sm text-muted-foreground">{m.bracket_tft_no_rotations()}</p>
	{/each}
</section>
