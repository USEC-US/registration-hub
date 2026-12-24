<script lang="ts">
	import TournamentCover from '#lib/components/tournaments/TournamentCover.svelte';
	import TournamentGameRow from '#lib/components/tournaments/TournamentGameRow.svelte';
	import { Separator } from '#lib/components/ui/separator/index.ts';
	import { plainText } from '#lib/plain-text.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { formatTournamentDateTime } from '#lib/time/tournament-time.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
</script>

<svelte:head>
	<title>{data.tournament.name} · {m.app_title()}</title>
	<meta
		name="description"
		content={plainText(data.tournament.description) || m.tournament_detail_meta_description()}
	/>
</svelte:head>

<h1 class="mt-3 mb-6 max-w-4xl font-heading text-3xl leading-tight font-semibold sm:text-5xl">
	{m.tournament_detail_title()}
</h1>
<article>
	<header class="overflow-hidden border border-(--line)">
		{#if data.tournament.cover_image}
			<TournamentCover
				src={data.tournament.cover_image}
				name={data.tournament.name}
				class="max-h-80"
			/>
		{/if}
		<div class="grid lg:grid-cols-[minmax(0,1.55fr)_minmax(18rem,0.45fr)]">
			<div class="p-5 sm:p-7 lg:p-9">
				<p class="text-xs font-semibold tracking-[0.16em] text-accent uppercase">
					{m.tournament_label()}
				</p>
				<h2 class="mt-3 font-heading text-2xl leading-tight font-semibold sm:text-5xl">
					{data.tournament.name}
				</h2>
				{#if data.tournament.description}
					<div class="rich-text mt-5 max-w-3xl text-base leading-7 text-(--text-muted)">
						<!-- eslint-disable-next-line svelte/no-at-html-tags -- sanitized by the API (nh3) -->
						{@html data.tournament.description}
					</div>
				{/if}
			</div>

			<dl
				class="grid gap-px border-t border-(--line) bg-(--line) text-sm sm:grid-cols-3 lg:grid-cols-1 lg:border-t-0 lg:border-l"
			>
				<div class="bg-(--surface-muted) p-4 sm:p-5">
					<dt class="text-xs text-(--text-muted)">{m.tournament_location()}</dt>
					<dd class="mt-1 font-medium">
						{data.tournament.location || m.tournament_location_tba()}
					</dd>
				</div>
				<div class="bg-(--surface-muted) p-4 sm:p-5">
					<dt class="text-xs text-(--text-muted)">{m.tournament_starts()}</dt>
					<dd class="font-mono-data mt-1 text-xs font-medium">
						{#if data.tournament.starts_at}
							<time datetime={data.tournament.starts_at}>
								{formatTournamentDateTime(
									data.tournament.starts_at,
									getLocale(),
									data.displayTimeZone
								)}
							</time>
						{:else}
							{m.tournament_schedule_tba()}
						{/if}
					</dd>
				</div>
				<div class="bg-(--surface-muted) p-4 sm:p-5">
					<dt class="text-xs text-(--text-muted)">{m.tournament_ends()}</dt>
					<dd class="font-mono-data mt-1 text-xs font-medium">
						{#if data.tournament.ends_at}
							<time datetime={data.tournament.ends_at}>
								{formatTournamentDateTime(
									data.tournament.ends_at,
									getLocale(),
									data.displayTimeZone
								)}
							</time>
						{:else}
							{m.tournament_schedule_tba()}
						{/if}
					</dd>
				</div>
			</dl>
		</div>
	</header>

	<section class="mt-9" aria-labelledby="configured-games-heading">
		<header class="flex items-center gap-3 pb-4">
			<span class="bracket-node" aria-hidden="true"></span>
			<div>
				<p class="text-xs font-semibold tracking-[0.14em] text-(--text-muted) uppercase">
					{m.tournament_games()}
				</p>
				<h2 class="mt-1 font-heading text-2xl font-semibold" id="configured-games-heading">
					{m.configured_games_heading()}
				</h2>
			</div>
		</header>
		<Separator class="mb-4" />

		{#if data.tournament.tournament_games.length > 0}
			<div class="flex flex-col gap-4">
				{#each data.tournament.tournament_games as game (game.id)}
					<TournamentGameRow
						tournament={data.tournament}
						{game}
						displayTimeZone={data.displayTimeZone}
					/>
				{/each}
			</div>
		{:else}
			<p
				class="border border-(--line) bg-(--surface-muted) p-6 text-sm text-(--text-muted)"
				role="status"
			>
				{m.empty_tournament_games()}
			</p>
		{/if}
	</section>
</article>
