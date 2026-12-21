<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { assignInternalLocation } from '#lib/auth/navigation.ts';
	import { match, resolve } from '$app/paths';
	import { page } from '$app/state';
	import { registerAccount, signIn } from '#lib/api/auth.ts';
	import type { InstitutionChoice } from '#lib/api/types.ts';
	import { saveSession } from '#lib/auth/session.ts';
	import { authState } from '#lib/states/auth-state.svelte.ts';
	import ErrorSummary from '#lib/components/forms/ErrorSummary.svelte';
	import Field from '#lib/components/forms/Field.svelte';
	import InstitutionCombobox from '#lib/components/forms/InstitutionCombobox.svelte';
	import TurnstileWidget from '#lib/components/forms/TurnstileWidget.svelte';
	import { formErrorsFrom } from '#lib/forms/api-errors.ts';
	import { localizeInternalHref, sanitizeInternalRedirect } from '#lib/navigation.ts';
	import * as m from '#lib/paraglide/messages.js';
	import Button from '#lib/components/ui/button/button.svelte';
	import * as Card from '#lib/components/ui/card/index.ts';
	import * as FormField from '#lib/components/ui/field/index.ts';
	import { Spinner } from '#lib/components/ui/spinner/index.ts';

	type RegistrationPhase = 'form' | 'signing-in' | 'recovery';

	const returnTo = $derived(
		sanitizeInternalRedirect(
			page.url.searchParams.get('redirect') ?? `/${localizeInternalHref('/account/profile')}`
		)
	);
	let ready = $state(false);
	onMount(() => {
		ready = true;
	});

	let email = $state('');
	let password = $state('');
	let turnstileToken = $state('');
	let signInTurnstileToken = $state('');
	let accountTurnstileWidget = $state<{ reset: () => void } | null>(null);
	let signInTurnstileWidget = $state<{ reset: () => void } | null>(null);
	let firstName = $state('');
	let lastName = $state('');
	let institutionChoice = $state<InstitutionChoice | undefined>(undefined);
	let phase = $state<RegistrationPhase>('form');
	let submitting = $state(false);
	let recoveryEmail = $state('');
	let fieldErrors = $state<Record<string, string[]>>({});
	let formErrors = $state<string[]>([]);

	async function signInNewAccount(): Promise<void> {
		const token = signInTurnstileToken;
		if (!token || !recoveryEmail) return;

		submitting = true;
		try {
			const request = signIn(recoveryEmail, password, token);
			signInTurnstileWidget?.reset();
			const tokens = await request;
			saveSession(tokens);
			void authState.initialize();
			const destination = resolve(returnTo);
			// `goto` rejects for paths outside the app's routes; load those as full pages.
			if (await match(destination)) await goto(destination);
			else assignInternalLocation(destination);
		} catch {
			password = '';
			phase = 'recovery';
		} finally {
			submitting = false;
		}
	}

	$effect(() => {
		if (phase !== 'signing-in' || !signInTurnstileToken || submitting) return;
		void signInNewAccount();
	});

	async function handleSubmit(event: SubmitEvent): Promise<void> {
		event.preventDefault();
		if (!ready || submitting || phase !== 'form') return;
		if (!turnstileToken) {
			formErrors = [m.turnstile_required()];
			return;
		}

		submitting = true;
		fieldErrors = {};
		formErrors = [];

		try {
			const institution = institutionChoice ?? { institution_label: '' };
			const request = registerAccount(
				{
					email,
					password,
					first_name: firstName,
					last_name: lastName,
					...institution
				},
				turnstileToken
			);
			accountTurnstileWidget?.reset();
			const account = await request;
			recoveryEmail = account.email;
			phase = 'signing-in';
			signInTurnstileToken = '';
		} catch (cause) {
			({ fieldErrors, formErrors } = formErrorsFrom(cause, m.auth_register_failed()));
		} finally {
			submitting = false;
		}
	}
</script>

<svelte:head>
	<title>{m.auth_register_heading()} · {m.app_title()}</title>
	<meta name="description" content={m.auth_register_intro()} />
</svelte:head>

<header class="grid border border-(--line) lg:grid-cols-[minmax(0,1.25fr)_minmax(16rem,0.75fr)]">
	<div class="p-5 sm:p-7 lg:p-9">
		<p class="text-xs font-semibold tracking-[0.16em] text-accent uppercase">
			{m.auth_register_kicker()}
		</p>
		<h1 class="mt-3 font-heading text-3xl leading-tight font-semibold sm:text-5xl">
			{m.auth_register_heading()}
		</h1>
		<p class="mt-5 max-w-2xl text-base leading-7 text-(--text-muted)">
			{m.auth_register_intro()}
		</p>
	</div>
	<div
		class="grid content-end border-t border-(--line) bg-(--surface-muted) p-5 lg:border-t-0 lg:border-l lg:p-7"
	>
		<p class="text-xs leading-5 text-(--text-muted)">{m.auth_profile_defaults_note()}</p>
	</div>
</header>

{#if phase === 'recovery'}
	<section
		class="mt-8 grid border border-(--line) lg:grid-cols-[minmax(13rem,0.42fr)_minmax(0,1fr)]"
	>
		<div class="bg-(--surface-muted) p-5 sm:p-6 lg:border-r lg:border-(--line)">
			<span class="bracket-node" aria-hidden="true"></span>
			<p class="font-mono-data mt-4 text-xs text-(--text-muted)">{recoveryEmail}</p>
		</div>
		<div class="p-5 sm:p-7" role="status">
			<h2 class="font-heading text-2xl font-semibold">{m.auth_account_created_heading()}</h2>
			<p class="mt-3 max-w-2xl text-sm leading-6 text-(--text-muted)">
				{m.auth_account_created_recovery()}
			</p>
			<a
				class="mt-6 inline-flex min-h-11 items-center border border-accent px-4 py-2 text-sm font-semibold text-accent"
				href={resolve(
					localizeInternalHref(`/auth/sign-in?redirect=${encodeURIComponent(`/${returnTo}`)}`)
				)}
			>
				{m.action_go_to_sign_in()}
			</a>
		</div>
	</section>
{:else if phase === 'signing-in'}
	<section
		class="mt-8 grid gap-4 border border-(--line) bg-(--surface-muted) p-6 text-sm"
		role="status"
	>
		<p>{m.auth_account_created_signing_in()}</p>
		<TurnstileWidget
			bind:this={signInTurnstileWidget}
			action="sign-in"
			bind:token={signInTurnstileToken}
		/>
	</section>
{:else}
	<Card.Root class="mt-8 grid gap-0 py-0 lg:grid-cols-[minmax(13rem,0.34fr)_minmax(0,1fr)]">
		<Card.Header class="bg-muted p-5 sm:p-6 lg:border-r">
			<Card.Title role="heading" aria-level={2}>{m.auth_identity_heading()}</Card.Title>
			<Card.Description class="mt-3 leading-6">{m.auth_identity_intro()}</Card.Description>
		</Card.Header>

		<form method="post" aria-busy={submitting} onsubmit={handleSubmit}>
			<Card.Content class="grid gap-5 p-5 sm:p-6">
				<ErrorSummary errors={formErrors} />
				<FormField.Group class="gap-5 md:grid md:grid-cols-2">
					<Field
						label={m.field_first_name()}
						name="first_name"
						autocomplete="given-name"
						required
						maxlength={150}
						error={fieldErrors.first_name?.[0]}
						bind:value={firstName}
					/>
					<Field
						label={m.field_last_name()}
						name="last_name"
						autocomplete="family-name"
						required
						maxlength={150}
						error={fieldErrors.last_name?.[0]}
						bind:value={lastName}
					/>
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
						autocomplete="new-password"
						required
						minlength={8}
						maxlength={128}
						hint={m.auth_password_hint()}
						error={fieldErrors.password?.[0]}
						bind:value={password}
					/>
					<InstitutionCombobox
						error={fieldErrors.institution?.[0] ??
							fieldErrors.institution_id?.[0] ??
							fieldErrors.institution_label?.[0]}
						bind:choice={institutionChoice}
					/>
					<TurnstileWidget
						bind:this={accountTurnstileWidget}
						action="account-register"
						bind:token={turnstileToken}
					/>
				</FormField.Group>
			</Card.Content>
			<Card.Footer class="flex flex-wrap justify-between gap-4 border-t">
				<p class="text-sm text-muted-foreground">
					{m.auth_have_account()}
					<a
						class="font-semibold text-primary"
						href={resolve(
							localizeInternalHref(`/auth/sign-in?redirect=${encodeURIComponent(`/${returnTo}`)}`)
						)}
					>
						{m.nav_sign_in()}
					</a>
				</p>
				<Button class="min-h-11" type="submit" disabled={!ready || submitting}>
					{#if submitting}<Spinner aria-hidden="true" />{/if}
					{submitting ? m.auth_creating_account() : m.action_create_account()}
				</Button>
			</Card.Footer>
		</form>
	</Card.Root>
{/if}
