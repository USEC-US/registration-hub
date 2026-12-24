<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { goto } from '$app/navigation';
	import { assignInternalLocation } from '#lib/auth/navigation.ts';
	import { match, resolve } from '$app/paths';
	import { page } from '$app/state';
	import { startSignIn } from '#lib/api/auth.ts';
	import ErrorSummary from '#lib/components/forms/ErrorSummary.svelte';
	import { formErrorsFrom } from '#lib/forms/api-errors.ts';
	import { sanitizeInternalRedirect } from '#lib/navigation.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { authState } from '#lib/states/auth-state.svelte.ts';
	import Button from '#lib/components/ui/button/button.svelte';
	import * as Card from '#lib/components/ui/card/index.ts';
	import { Spinner } from '#lib/components/ui/spinner/index.ts';

	// Codes from ERRORS in server/accounts/adapters.py.
	const refusals: Record<string, () => string> = {
		cancelled: m.auth_error_cancelled,
		disabled: m.auth_error_disabled,
		no_email: m.auth_error_no_email,
		email_taken: m.auth_error_email_taken
	};

	let ready = $state(false);
	let submitting = $state(false);
	let formErrors = $state<string[]>([]);
	let errorRegion = $state<HTMLDivElement>();
	let leaving = false;

	const destination = $derived(
		resolve(sanitizeInternalRedirect(page.url.searchParams.get('redirect')))
	);

	onMount(() => {
		ready = true;
		const code = page.url.searchParams.get('error');
		if (code) void showErrors([(refusals[code] ?? m.auth_sign_in_failed)()]);
	});

	async function leave(): Promise<void> {
		if (leaving) return;
		leaving = true;
		// `goto` rejects for paths outside the app's routes; load those as full pages.
		if (await match(destination)) await goto(destination);
		else assignInternalLocation(destination);
	}

	$effect(() => {
		if (authState.status === 'signed-in') void leave();
	});

	async function showErrors(errors: string[]): Promise<void> {
		formErrors = errors;
		await tick();
		errorRegion?.focus();
	}

	async function signIn(): Promise<void> {
		if (submitting) return;
		submitting = true;
		formErrors = [];
		try {
			await startSignIn(destination);
		} catch (cause) {
			submitting = false;
			void showErrors(formErrorsFrom(cause, m.auth_sign_in_failed()).formErrors);
		}
	}
</script>

<!-- Going back from Authentik can restore this page exactly as it was left. -->
<svelte:window onpageshow={() => (submitting = false)} />

<svelte:head>
	<title>{m.auth_sign_in_heading()} · {m.app_title()}</title>
	<meta name="description" content={m.auth_sign_in_intro()} />
</svelte:head>

<header class="grid border border-(--line) lg:grid-cols-[minmax(0,1.25fr)_minmax(16rem,0.75fr)]">
	<div class="p-5 sm:p-7 lg:p-9">
		<p class="text-xs font-semibold tracking-[0.16em] text-accent uppercase">
			{m.auth_sign_in_kicker()}
		</p>
		<h1 class="mt-3 font-heading text-3xl leading-tight font-semibold sm:text-5xl">
			{m.auth_sign_in_heading()}
		</h1>
		<p class="mt-5 max-w-2xl text-base leading-7 text-(--text-muted)">
			{m.auth_sign_in_intro()}
		</p>
	</div>
	<div
		class="grid content-end border-t border-(--line) bg-(--surface-muted) p-5 lg:border-t-0 lg:border-l lg:p-7"
	>
		<p class="text-xs font-semibold tracking-[0.14em] text-(--text-muted) uppercase">
			{m.auth_access_note()}
		</p>
		<span class="bracket-node mt-4" aria-hidden="true"></span>
	</div>
</header>

<p class="mt-6 text-sm text-muted-foreground">{m.registration_account_benefits_description()}</p>

<Card.Root class="mt-8 py-5 sm:py-6">
	<Card.Header>
		<Card.Title class="font-heading text-2xl font-bold" role="heading" aria-level={2}>
			{m.auth_usec_account_heading()}
		</Card.Title>
		<Card.Description class="mt-2 leading-6">{m.auth_usec_account_intro()}</Card.Description>
	</Card.Header>
	<Card.Content class="grid justify-items-start gap-5">
		<div bind:this={errorRegion} tabindex="-1" class="w-full outline-none empty:hidden">
			<ErrorSummary errors={formErrors} />
		</div>
		<Button class="min-h-11" disabled={!ready || submitting} onclick={signIn}>
			{#if submitting}<Spinner aria-hidden="true" />{/if}
			{submitting ? m.auth_redirecting_to_sign_in() : m.auth_continue_with_usec()}
		</Button>
	</Card.Content>
</Card.Root>
