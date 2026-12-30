<script lang="ts">
	import { invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { onMount } from 'svelte';
	import { SvelteMap } from 'svelte/reactivity';
	import { competitionDependency } from '#lib/api/competitions.ts';
	import CompetitionChangesSection from '#lib/components/competitions/CompetitionChangesSection.svelte';
	import EliminationStage from '#lib/components/competitions/EliminationStage.svelte';
	import GroupAndSwissStage from '#lib/components/competitions/GroupAndSwissStage.svelte';
	import QualificationSection from '#lib/components/competitions/QualificationSection.svelte';
	import TftStage from '#lib/components/competitions/TftStage.svelte';
	import {
		buildMatchLabels,
		lifecycleLabel,
		stageStatusLabel,
		type MatchLabel
	} from '#lib/components/competitions/competition-formatters.ts';
	import LiveIndicator from '#lib/components/realtime/LiveIndicator.svelte';
	import * as Alert from '#lib/components/ui/alert/index.ts';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import { Button } from '#lib/components/ui/button/index.ts';
	import * as Field from '#lib/components/ui/field/index.ts';
	import { localizeInternalHref } from '#lib/navigation.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { createRefetcher, subscribe } from '#lib/realtime/socket.svelte.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
	let showAllChanges = $state(false);
	let stageId = $state<number | undefined>();
	const selectedStage = $derived.by(() => {
		if (data.state !== 'ready') return null;
		const sorted = [...data.competition.stages].sort((a, b) => b.sequence - a.sequence);
		return (
			data.competition.stages.find((stage) => stage.id === (stageId ?? data.selectedStageId)) ??
			sorted.find((stage) => stage.draw_state === 'PUBLISHED') ??
			sorted[0]
		);
	});
	const isSwiss = $derived(
		selectedStage?.format === 'SWISS_FIXED' || selectedStage?.format === 'SWISS_THRESHOLD'
	);
	const isTft = $derived(selectedStage?.format === 'TFT');
	const requestedStageId = $derived(data.state === 'ready' ? data.selectedStageId : undefined);
	$effect(() => {
		stageId = requestedStageId;
		groupId = '';
		roundId = '';
	});
	let groupId = $state('');
	let roundId = $state('');
	let hydrated = $state(false);
	onMount(() => {
		hydrated = true;
	});
	let live = $state(false);
	const shownRevision = $derived(
		data.state === 'ready' ? data.competition.competition_revision : null
	);
	// A primitive, so a reload (a new `data` object) does not re-run the subscribe effect.
	const gameId = $derived(data.gameId);
	const refetch = createRefetcher(() => invalidate(competitionDependency(gameId)));
	// Also subscribed while unavailable or refreshing, so a bracket appears once it is published.
	$effect(() => {
		if (!Number.isInteger(gameId) || gameId < 1) return;
		live = false;
		return subscribe(`division:${gameId}`, (event) => {
			if (event.type === 'status') live = event.live;
			else if (event.type === 'resync') refetch();
			else if (
				shownRevision === null ||
				event.revision === undefined ||
				event.revision > shownRevision
			)
				refetch();
		});
	});

	const tournamentHref = $derived(resolve(localizeInternalHref(`/tournaments/${data.slug}`)));
	const bracketHref = $derived(
		resolve(
			localizeInternalHref(
				`/tournaments/${data.slug}/games/${data.gameId}/bracket${selectedStage ? `?stage=${selectedStage.id}` : ''}`
			)
		)
	);
	const matchLabels = $derived(
		data.state === 'ready'
			? buildMatchLabels(data.competition.stages)
			: new SvelteMap<number, MatchLabel>()
	);
</script>

<svelte:head>
	<title>{m.bracket_title()} · {m.app_title()}</title>
	<meta name="description" content={m.bracket_meta_description()} />
</svelte:head>

<div class="mx-auto flex max-w-7xl min-w-0 flex-col gap-8">
	<a
		class="w-fit py-1 text-sm font-medium text-primary underline underline-offset-4"
		href={tournamentHref}
	>
		{m.bracket_back_to_tournament()}
	</a>

	{#if data.state === 'unavailable'}
		<section class="rounded-xl border bg-muted/30 p-6" role="status">
			<h1 class="font-heading text-3xl font-semibold">{m.bracket_title()}</h1>
			<p class="mt-3 max-w-2xl text-muted-foreground">{m.bracket_unavailable()}</p>
		</section>
	{:else if data.state === 'refresh'}
		<section class="rounded-xl border bg-muted/30 p-6" role="status">
			<h1 class="font-heading text-3xl font-semibold">{m.bracket_title()}</h1>
			<p class="mt-3 max-w-2xl text-muted-foreground">{m.bracket_refresh_required()}</p>
			<a
				class="mt-4 inline-flex font-semibold text-primary underline underline-offset-4"
				href={bracketHref}
			>
				{m.bracket_refresh()}
			</a>
		</section>
	{:else}
		{@const stage = selectedStage ?? data.competition.stages[0]}
		<header class="flex flex-col gap-4 border-b pb-6 sm:flex-row sm:items-end sm:justify-between">
			<div>
				<p class="text-sm font-medium text-muted-foreground">{data.competition.tournament_name}</p>
				<h1 class="mt-1 font-heading text-3xl font-semibold sm:text-5xl">
					{data.competition.game_name} · {m.bracket_title()}
				</h1>
				<p class="mt-2 text-muted-foreground">{stage.name}</p>
			</div>
			<div class="flex flex-wrap items-center gap-3">
				<LiveIndicator {live} /><Badge variant="outline" class="w-fit">
					{stageStatusLabel(stage.status)}
				</Badge><Button variant="outline" href={bracketHref}>
					{m.bracket_refresh()}
				</Button>
			</div>
		</header>

		<Field.FieldGroup>
			<Field.Field>
				<Field.FieldLabel for="stage-select">{m.bracket_stage_selection()}</Field.FieldLabel>
				<select
					id="stage-select"
					disabled={!hydrated}
					value={String(stage.id)}
					class="h-10 rounded-md border bg-background px-3"
					onchange={(event) => {
						stageId = Number(event.currentTarget.value);
						groupId = '';
						roundId = '';
					}}
				>
					{#each data.competition.stages as item (item.id)}<option value={String(item.id)}>
							{item.sequence}. {item.name} · {lifecycleLabel(item.lifecycle_state)}
						</option>{/each}
				</select>
			</Field.Field>
		</Field.FieldGroup>
		<Badge variant="outline" class="w-fit">{lifecycleLabel(stage.lifecycle_state)}</Badge>
		{#if data.competition.ending}<Alert.Root>
				<Alert.Title>{m.bracket_competition_ended()}</Alert.Title>
				<Alert.Description>
					{data.competition.ending.champion?.display_name ?? m.bracket_no_champion()} · {m.bracket_frozen_contests()}
				</Alert.Description>
			</Alert.Root>{/if}
		{#if stage.draw_state === 'AWAITING_REPLACEMENT'}<Alert.Root>
				<Alert.Title>{m.bracket_awaiting_replacement()}</Alert.Title><Alert.Description>
					{m.bracket_replacement_help()}
				</Alert.Description>
			</Alert.Root>{/if}

		<QualificationSection {stage} />

		{#if isSwiss || stage.format === 'ROUND_ROBIN'}
			<GroupAndSwissStage
				{stage}
				{groupId}
				{roundId}
				{hydrated}
				labels={matchLabels}
				displayTimeZone={data.displayTimeZone}
				ongroupchange={(id) => {
					groupId = id;
					roundId = '';
				}}
				onroundchange={(id) => {
					roundId = id;
				}}
			/>
		{:else if isTft}
			<TftStage {stage} />
		{:else}
			<EliminationStage {stage} labels={matchLabels} displayTimeZone={data.displayTimeZone} />
		{/if}

		<CompetitionChangesSection
			changes={data.changes}
			stages={data.competition.stages}
			labels={matchLabels}
			displayTimeZone={data.displayTimeZone}
			showAll={showAllChanges}
			onshowall={() => {
				showAllChanges = true;
			}}
		/>
	{/if}
</div>
