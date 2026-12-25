<script lang="ts">
	import { paymentLinkLabel, paymentStatusMessage } from '#lib/registrations/payment-status.ts';
	import { dateLocale, NUMERIC_DATE_OPTIONS } from '#lib/time/date-format.ts';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { ApiRequestError } from '#lib/api/client.ts';
	import { listRegistrations } from '#lib/api/registrations.ts';
	import type { RegistrationRead, RegistrationStatus } from '#lib/api/types.ts';
	import { replaceInternalLocation } from '#lib/auth/navigation.ts';
	import { authState } from '#lib/states/auth-state.svelte.ts';
	import ErrorSummary from '#lib/components/forms/ErrorSummary.svelte';
	import { formErrorsFrom } from '#lib/forms/api-errors.ts';
	import { formatMoney } from '#lib/money.ts';
	import { localizeInternalHref } from '#lib/navigation.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import * as Card from '#lib/components/ui/card/index.ts';
	import { Skeleton } from '#lib/components/ui/skeleton/index.ts';
	import { onMount } from 'svelte';

	let registrations = $state<RegistrationRead[]>([]);
	let loading = $state(true);
	let redirecting = $state(false);
	let formErrors = $state<string[]>([]);

	function signInHref(): string {
		const currentHref = `${page.url.pathname}${page.url.search}${page.url.hash}`;
		return `${resolve(localizeInternalHref('/auth/sign-in'))}?redirect=${encodeURIComponent(currentHref)}`;
	}

	function navigateToSignIn(): void {
		if (redirecting) return;
		redirecting = true;
		replaceInternalLocation(signInHref());
	}

	function isAuthenticationError(cause: unknown): boolean {
		return cause instanceof ApiRequestError && cause.status === 401;
	}

	function statusLabel(status: RegistrationStatus): string {
		switch (status) {
			case 'EXPIRED':
				return m.status_EXPIRED();
			case 'SUBMITTED':
				return m.status_SUBMITTED();
			case 'UNDER_REVIEW':
				return m.status_UNDER_REVIEW();
			case 'APPROVED':
				return m.status_APPROVED();
			case 'REJECTED':
				return m.status_REJECTED();
			case 'WITHDRAWN':
				return m.status_WITHDRAWN();
		}
	}

	function formatDate(value: string): string {
		return new Intl.DateTimeFormat(dateLocale(getLocale()), { ...NUMERIC_DATE_OPTIONS }).format(
			new Date(value)
		);
	}

	function formatFee(registration: RegistrationRead): string {
		return formatMoney(registration.fee_amount_snapshot, registration.fee_currency_snapshot);
	}

	function statusClass(status: RegistrationStatus): string {
		switch (status) {
			case 'APPROVED':
				return 'border-success text-success';
			case 'REJECTED':
				return 'border-destructive text-destructive';
			default:
				return '';
		}
	}

	onMount(async () => {
		const user = await authState.initialize();
		if (!user) {
			loading = false;
			if (authState.status === 'signed-out') navigateToSignIn();
			else formErrors = [m.registrations_load_failed()];
			return;
		}

		try {
			registrations = await listRegistrations(user.id);
		} catch (cause) {
			if (isAuthenticationError(cause)) {
				navigateToSignIn();
				return;
			}
			({ formErrors } = formErrorsFrom(cause, m.registrations_load_failed()));
		} finally {
			loading = false;
		}
	});
</script>

<svelte:head>
	<title>{m.registrations_heading()} · {m.app_title()}</title>
	<meta name="description" content={m.registrations_intro()} />
</svelte:head>

<header class="grid border border-(--line) lg:grid-cols-[minmax(0,1.55fr)_minmax(15rem,0.45fr)]">
	<div class="p-5 sm:p-7 lg:p-9">
		<p class="text-xs font-semibold tracking-[0.16em] text-accent uppercase">
			{m.registrations_kicker()}
		</p>
		<h1 class="mt-3 font-heading text-3xl leading-tight font-semibold sm:text-5xl">
			{m.registrations_heading()}
		</h1>
		<p class="mt-5 max-w-2xl text-base leading-7 text-(--text-muted)">
			{m.registrations_intro()}
		</p>
	</div>
	<div
		class="grid content-end border-t border-(--line) bg-(--surface-muted) p-5 lg:border-t-0 lg:border-l lg:p-7"
	>
		<span class="bracket-node" aria-hidden="true"></span>
	</div>
</header>

{#if loading || redirecting}
	<section class="mt-8 flex flex-col gap-4" role="status">
		<p class="text-sm text-muted-foreground">
			{redirecting ? m.auth_redirecting_to_sign_in() : m.registrations_loading()}
		</p>
		<Skeleton class="h-28 w-full" />
		<Skeleton class="h-28 w-full" />
	</section>
{:else if formErrors.length > 0}
	<section class="mt-8"><ErrorSummary errors={formErrors} /></section>
{:else if registrations.length === 0}
	<Card.Root class="mt-8">
		<Card.Content role="status" class="text-muted-foreground">
			{m.empty_registrations()}
		</Card.Content>
	</Card.Root>
{:else}
	<section class="mt-8 flex flex-col gap-4" aria-label={m.registrations_heading()}>
		{#each registrations as registration, index (registration.id)}
			{@const paymentLink = paymentLinkLabel(registration)}
			<Card.Root
				class="relative grid gap-0 py-0 lg:grid-cols-[5rem_minmax(0,1fr)_minmax(13rem,0.42fr)]"
			>
				<Card.Header class="grid content-center bg-muted p-4 lg:row-span-2 lg:border-r">
					<span class="font-mono-data text-2xl font-semibold text-primary">
						{String(index + 1).padStart(2, '0')}
					</span>
				</Card.Header>
				<Card.Content class="p-5">
					<div class="flex flex-wrap items-center gap-3">
						<Badge
							variant={registration.status === 'REJECTED' ? 'destructive' : 'outline'}
							class={statusClass(registration.status)}
						>
							{statusLabel(registration.status)}
						</Badge>
						<span class="text-xs text-muted-foreground">
							{registration.tournament_game.game_name}
						</span>
					</div>
					<Card.Title class="mt-3">
						<h2>
							<!-- Stretched over the card, so the payment link can sit inside it. -->
							<a
								class="outline-none after:absolute after:inset-0 focus-visible:after:outline focus-visible:after:-outline-offset-2 focus-visible:after:outline-ring"
								href={resolve(localizeInternalHref(`/account/registrations/${registration.id}`))}
							>
								{registration.tournament_game.tournament_name}
								<span class="sr-only">{registration.tournament_game.game_name}</span>
							</a>
						</h2>
					</Card.Title>
					{#if registration.team_name}
						<Card.Description class="mt-2">
							{registration.team_tag ? `[${registration.team_tag}] ` : ''}{registration.team_name}
						</Card.Description>
					{/if}
					<p class="mt-4 text-sm">{paymentStatusMessage(registration)}</p>
					{#if registration.decision_reason}
						<p class="mt-1 text-sm whitespace-pre-line">
							{m.registration_decision_reason({ reason: registration.decision_reason })}
						</p>
					{/if}
					{#if paymentLink}
						<a
							class="relative z-10 mt-2 inline-block py-1 text-sm underline"
							href={resolve(localizeInternalHref(`/registrations/${registration.id}/payment`))}
						>
							{paymentLink}
						</a>
					{/if}
				</Card.Content>
				<Card.Footer class="block p-0 lg:row-span-2 lg:border-l">
					<dl class="grid grid-cols-2 gap-px bg-border text-sm lg:grid-cols-1">
						<div class="bg-card p-4">
							<dt class="text-xs text-muted-foreground">{m.registration_submitted_label()}</dt>
							<dd class="font-mono-data mt-1 text-xs font-semibold">
								<time datetime={registration.submitted_at}>
									{formatDate(registration.submitted_at)}
								</time>
							</dd>
						</div>
						<div class="bg-card p-4">
							<dt class="text-xs text-muted-foreground">{m.game_fee()}</dt>
							<dd class="font-mono-data mt-1 text-xs font-semibold">{formatFee(registration)}</dd>
						</div>
					</dl>
				</Card.Footer>
			</Card.Root>
		{/each}
	</section>
{/if}
