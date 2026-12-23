<script lang="ts">
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { Button } from '#lib/components/ui/button/index.ts';
	import { localizeInternalHref } from '#lib/navigation.ts';
	import * as m from '#lib/paraglide/messages.js';

	const missing = $derived(page.status === 404);
	const title = $derived(missing ? m.error_not_found_title() : m.error_unexpected_title());
</script>

<svelte:head>
	<title>{title} · {m.app_title()}</title>
</svelte:head>

<section class="mx-auto flex max-w-xl flex-col items-start gap-4 py-12 sm:py-20">
	<p class="font-mono-data text-5xl font-semibold text-primary">{page.status}</p>
	<h1 class="text-3xl font-bold">{title}</h1>
	<p class="leading-7 text-muted-foreground">
		{missing ? m.error_not_found_description() : m.error_unexpected_description()}
	</p>
	<div class="mt-4 flex flex-wrap gap-3">
		{#if !missing}
			<Button onclick={() => location.reload()}>{m.error_retry()}</Button>
		{/if}
		<Button
			variant={missing ? 'default' : 'outline'}
			href={resolve(localizeInternalHref('/tournaments'))}
		>
			{m.action_browse_tournaments()}
		</Button>
		<Button variant="outline" href={resolve(localizeInternalHref('/'))}>{m.error_home()}</Button>
	</div>
</section>
