<script lang="ts">
	import type { PublicCompetitionStage } from '#lib/api/types.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { scrollFade } from '#lib/scroll-fade.ts';
	import {
		DOUBLE_SECTIONS,
		roundLabel,
		sectionLabel,
		type MatchLabel
	} from './competition-formatters.ts';
	import MatchCard from './MatchCard.svelte';

	let {
		stage,
		labels,
		displayTimeZone
	}: {
		stage: PublicCompetitionStage;
		labels: ReadonlyMap<number, MatchLabel>;
		displayTimeZone: string;
	} = $props();
</script>

{#if stage.champion || stage.completed_without_champion}
	<section
		class="rounded-xl border border-primary/40 bg-primary/5 p-5"
		aria-labelledby="champion-heading"
	>
		<h2 id="champion-heading" class="text-sm font-semibold text-primary">
			{m.bracket_champion()}
		</h2>
		<p class="mt-2 font-heading text-2xl font-semibold">
			{stage.champion?.display_name ?? m.bracket_no_champion()}
		</p>
	</section>
{/if}

<section aria-labelledby="bracket-rounds-heading">
	<div class="mb-4 flex items-end justify-between gap-4">
		<h2 id="bracket-rounds-heading" class="font-heading text-2xl font-semibold">
			{m.bracket_rounds()}
		</h2>
		<p class="text-sm text-muted-foreground">
			{m.bracket_entries({ count: stage.entries.length })}
		</p>
	</div>

	{#if stage.format === 'DOUBLE_ELIMINATION'}
		<p class="mb-6 text-sm text-muted-foreground">
			{stage.grand_final_policy === 'RESET'
				? m.bracket_reset_policy()
				: m.bracket_no_reset_policy()}
		</p>
		<nav
			class="mb-6 flex flex-wrap gap-x-5 gap-y-1 text-sm font-medium"
			aria-label={m.bracket_sections()}
		>
			{#each DOUBLE_SECTIONS.filter( (section) => stage.rounds.some((round) => round.section === section) ) as section (section)}
				<a
					class="py-1 text-primary underline underline-offset-4"
					href={`#section-${section.toLowerCase()}`}
				>
					{sectionLabel(section)}
				</a>
			{/each}
		</nav>
		{#each DOUBLE_SECTIONS as section (section)}
			{@const rounds = stage.rounds.filter((round) => round.section === section)}
			{#if rounds.length}
				<section class="mb-8" aria-labelledby={`section-${section.toLowerCase()}`}>
					<h3
						id={`section-${section.toLowerCase()}`}
						class="mb-4 font-heading text-xl font-semibold"
					>
						{sectionLabel(section)}
					</h3>
					<!-- svelte-ignore a11y_no_noninteractive_tabindex (scrolling bracket needs keyboard focus) -->
					<div
						class="desktop-bracket hidden overflow-x-auto pb-4 md:block"
						{@attach scrollFade}
						role="region"
						aria-label={sectionLabel(section)}
						tabindex="0"
					>
						<div class="grid min-w-max auto-cols-[18rem] grid-flow-col gap-10 pr-8">
							{#each rounds as round (round.id)}
								<section class="bracket-round flex min-h-[28rem] flex-col">
									<h4 class="mb-4 text-center font-semibold">{roundLabel(round)}</h4>
									<ol class="flex flex-1 flex-col justify-around gap-6">
										{#each round.matches as match (match.id)}
											<MatchCard
												{match}
												{labels}
												stageLifecycleState={stage.lifecycle_state}
												{displayTimeZone}
											/>
										{/each}
									</ol>
								</section>
							{/each}
						</div>
					</div>
					<div class="mobile-bracket flex flex-col gap-8 md:hidden">
						{#each rounds as round (round.id)}
							<section>
								<h4 class="mb-3 font-semibold">{roundLabel(round)}</h4>
								<ol class="flex flex-col gap-4">
									{#each round.matches as match (match.id)}
										<MatchCard
											{match}
											{labels}
											stageLifecycleState={stage.lifecycle_state}
											{displayTimeZone}
										/>
									{/each}
								</ol>
							</section>
						{/each}
					</div>
				</section>
			{/if}
		{/each}
	{:else}
		<!-- svelte-ignore a11y_no_noninteractive_tabindex (scrolling bracket needs keyboard focus) -->
		<div
			class="desktop-bracket hidden overflow-x-auto pb-4 md:block"
			{@attach scrollFade}
			role="region"
			aria-label={m.bracket_rounds()}
			tabindex="0"
		>
			<div class="grid min-w-max auto-cols-[18rem] grid-flow-col gap-10 pr-8">
				{#each stage.rounds as round, index (round.id)}
					<section
						class="bracket-round flex min-h-[28rem] flex-col"
						aria-labelledby={`round-${round.id}-desktop`}
					>
						<h3 id={`round-${round.id}-desktop`} class="mb-4 text-center font-semibold">
							{index === stage.rounds.length - 1
								? m.bracket_final_round()
								: m.bracket_round({ number: round.number })}
						</h3>
						<ol class="flex flex-1 flex-col justify-around gap-6">
							{#each round.matches as match (match.id)}
								<MatchCard
									{match}
									{labels}
									stageLifecycleState={stage.lifecycle_state}
									{displayTimeZone}
								/>
							{/each}
						</ol>
					</section>
				{/each}
			</div>
		</div>

		<div class="mobile-bracket flex flex-col gap-8 md:hidden">
			{#each stage.rounds as round, index (round.id)}
				<section aria-labelledby={`round-${round.id}-mobile`}>
					<h3 id={`round-${round.id}-mobile`} class="mb-3 font-semibold">
						{index === stage.rounds.length - 1
							? m.bracket_final_round()
							: m.bracket_round({ number: round.number })}
					</h3>
					<ol class="flex flex-col gap-4">
						{#each round.matches as match (match.id)}
							<MatchCard
								{match}
								{labels}
								stageLifecycleState={stage.lifecycle_state}
								{displayTimeZone}
							/>
						{/each}
					</ol>
				</section>
			{/each}
		</div>
	{/if}
</section>

<style>
	@media (min-width: 768px) {
		.bracket-round :global(.bracket-match)::after {
			position: absolute;
			top: 50%;
			left: 100%;
			width: 2.5rem;
			border-top: 1px solid var(--border);
			content: '';
		}

		.bracket-round:last-child :global(.bracket-match)::after {
			display: none;
		}
	}
</style>
