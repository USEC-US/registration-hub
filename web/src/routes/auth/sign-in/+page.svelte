<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { goto } from '$app/navigation';
	import { assignInternalLocation } from '#lib/auth/navigation.ts';
	import { match, resolve } from '$app/paths';
	import { page } from '$app/state';
	import ErrorSummary from '#lib/components/forms/ErrorSummary.svelte';
	import Field from '#lib/components/forms/Field.svelte';
	import TurnstileWidget from '#lib/components/forms/TurnstileWidget.svelte';
	import { formErrorsFrom } from '#lib/forms/api-errors.ts';
	import { localizeInternalHref, sanitizeInternalRedirect } from '#lib/navigation.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { authState } from '#lib/states/auth-state.svelte.ts';
	import Button from '#lib/components/ui/button/button.svelte';
	import * as Card from '#lib/components/ui/card/index.ts';
	import * as FormField from '#lib/components/ui/field/index.ts';
	import { Spinner } from '#lib/components/ui/spinner/index.ts';

	let ready = $state(false);
	onMount(() => {
		ready = true;
	});

	let email = $state('');
	let password = $state('');
	let turnstileToken = $state('');
	let turnstileWidget = $state<{ reset: () => void } | null>(null);
	let submitting = $state(false);
	let fieldErrors = $state<Record<string, string[]>>({});
	let formErrors = $state<string[]>([]);
	let errorRegion = $state<HTMLDivElement>();
	let leaving = false;

	async function leave(): Promise<void> {
		if (leaving) return;
		leaving = true;
		const destination = resolve(sanitizeInternalRedirect(page.url.searchParams.get('redirect')));
		// `goto` rejects for paths outside the app's routes; load those as full pages.
		if (await match(destination)) await goto(destination);
		else assignInternalLocation(destination);
	}

	$effect(() => {
		if (authState.status === 'signed-in') void leave();
	});

	async function showErrors(): Promise<void> {
		await tick();
		errorRegion?.focus();
	}

	async function handleSubmit(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		if (!ready || submitting) return;
		if (!turnstileToken) {
			formErrors = [m.turnstile_required()];
			return;
		}

		submitting = true;
		fieldErrors = {};
		formErrors = [];

		try {
			const request = authState.signIn(email, password, turnstileToken);
			turnstileWidget?.reset();
			const user = await request;
			if (!user) {
				formErrors = [m.auth_sign_in_failed()];
				void showErrors();
				return;
			}

			await leave();
		} catch (cause) {
			({ fieldErrors, formErrors } = formErrorsFrom(cause, m.auth_sign_in_failed()));
			void showErrors();
		} finally {
			submitting = false;
		}
	}
</script>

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

<Card.Root class="mt-8 grid gap-0 lg:grid-cols-[minmax(13rem,0.42fr)_minmax(0,1fr)]">
	<Card.Header class="bg-muted p-5 sm:p-6 lg:border-r">
		<Card.Title class="font-heading text-2xl font-bold" role="heading" aria-level={2}>
			{m.auth_credentials_heading()}
		</Card.Title>
		<Card.Description class="mt-3 leading-6">{m.auth_credentials_intro()}</Card.Description>
	</Card.Header>

	<form method="post" aria-busy={submitting} onsubmit={handleSubmit}>
		<Card.Content class="grid gap-5 p-5 sm:p-6">
			<div bind:this={errorRegion} tabindex="-1" class="outline-none empty:hidden">
				<ErrorSummary errors={formErrors} />
			</div>
			<FormField.Group class="gap-5">
				<Field
					label={m.field_email()}
					name="email"
					type="email"
					autocomplete="username"
					spellcheck={false}
					required
					maxlength={254}
					error={fieldErrors.email?.[0]}
					bind:value={email}
				/>
				<Field
					label={m.field_password()}
					name="password"
					type="password"
					autocomplete="current-password"
					required
					error={fieldErrors.password?.[0]}
					bind:value={password}
				/>
				<TurnstileWidget bind:this={turnstileWidget} action="sign-in" bind:token={turnstileToken} />
			</FormField.Group>
		</Card.Content>
		<Card.Footer class="flex flex-wrap justify-between gap-4 border-t">
			<div class="grid gap-2 text-sm text-muted-foreground">
				<p>
					{m.auth_need_account()}
					<a
						class="font-semibold text-primary"
						href={resolve(localizeInternalHref('/auth/register'))}
					>
						{m.action_create_account()}
					</a>
				</p>
				<p>
					{m.auth_forgot_password()}
					<a class="font-semibold text-primary" href="https://facebook.com/hcmusec">
						{m.auth_contact_usec()}
					</a>
				</p>
			</div>
			<Button class="min-h-11" type="submit" disabled={!ready || submitting}>
				{#if submitting}<Spinner aria-hidden="true" />{/if}
				{submitting ? m.auth_signing_in() : m.nav_sign_in()}
			</Button>
		</Card.Footer>
	</form>
</Card.Root>
