<script lang="ts">
	import { paymentLinkLabel, paymentStatusMessage } from '#lib/registrations/payment-status.ts';
	import { dateLocale, NUMERIC_DATE_OPTIONS } from '#lib/time/date-format.ts';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { ApiRequestError } from '#lib/api/client.ts';
	import { getRegistration } from '#lib/api/registrations.ts';
	import type { RegistrationRead, RegistrationStatus } from '#lib/api/types.ts';
	import { replaceInternalLocation } from '#lib/auth/navigation.ts';
	import { authState } from '#lib/states/auth-state.svelte.ts';
	import ErrorSummary from '#lib/components/forms/ErrorSummary.svelte';
	import PaymentAttemptForm from '#lib/components/registrations/PaymentAttemptForm.svelte';
	import StatusTimeline from '#lib/components/registrations/StatusTimeline.svelte';
	import { formErrorsFrom } from '#lib/forms/api-errors.ts';
	import { formatMoney } from '#lib/money.ts';
	import { localizeInternalHref } from '#lib/navigation.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import * as Card from '#lib/components/ui/card/index.ts';
	import { Skeleton } from '#lib/components/ui/skeleton/index.ts';
	import { onMount } from 'svelte';
	import LiveIndicator from '#lib/components/realtime/LiveIndicator.svelte';
	import { createRefetcher, subscribe } from '#lib/realtime/socket.svelte.ts';

	let userId = $state<number | null>(null);
	let registration = $state<RegistrationRead | null>(null);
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
		return new Intl.DateTimeFormat(dateLocale(getLocale()), {
			...NUMERIC_DATE_OPTIONS,
			hour: 'numeric',
			minute: '2-digit'
		}).format(new Date(value));
	}

	function formatFee(): string {
		if (!registration) return '';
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

	async function refreshRegistration(): Promise<void> {
		if (!userId) return;
		try {
			registration = await getRegistration(userId, Number(page.params.id));
			formErrors = [];
		} catch (cause) {
			if (isAuthenticationError(cause)) {
				navigateToSignIn();
				return;
			}
			({ formErrors } = formErrorsFrom(cause, m.registration_detail_load_failed()));
		}
	}

	let live = $state(false);
	const refetch = createRefetcher(refreshRegistration);
	// Derived, so that a new `page.params` with the same ID does not reconnect.
	const registrationId = $derived(Number(page.params.id));
	$effect(() => {
		if (!userId || !Number.isInteger(registrationId)) return;
		const auth = { userId };
		return subscribe(
			`registration:${registrationId}`,
			(event) => {
				if (event.type === 'status') live = event.live;
				else refetch();
			},
			() => auth
		);
	});

	onMount(async () => {
		userId = (await authState.initialize())?.id ?? null;
		if (!userId) {
			loading = false;
			if (authState.status === 'signed-out') navigateToSignIn();
			else formErrors = [m.registration_detail_load_failed()];
			return;
		}

		try {
			await refreshRegistration();
		} finally {
			loading = false;
		}
	});
</script>

<svelte:head>
	<title
		>{registration
			? m.registration_detail_heading({ id: registration.id })
			: m.nav_my_registrations()} · {m.app_title()}</title
	>
	<meta name="description" content={m.registration_detail_intro()} />
</svelte:head>

{#if loading || redirecting}
	<section class="flex flex-col gap-4" role="status">
		<p class="text-sm text-muted-foreground">
			{redirecting ? m.auth_redirecting_to_sign_in() : m.registration_detail_loading()}
		</p>
		<Skeleton class="h-48 w-full" />
		<Skeleton class="h-64 w-full" />
	</section>
{:else if registration && userId}
	{@const paymentLink = paymentLinkLabel(registration)}
	<article>
		<Card.Root class="grid gap-0 py-0 lg:grid-cols-[minmax(0,1.45fr)_minmax(17rem,0.55fr)]">
			<Card.Header class="p-5 sm:p-7 lg:p-9">
				<p class="text-xs font-semibold tracking-[0.16em] text-accent uppercase">
					{registration.tournament_game.tournament_name}
				</p>
				<Card.Title class="mt-3">
					<h1>
						{registration.team_tag ? `[${registration.team_tag}] ` : ''}{registration.team_name ||
							registration.tournament_game.game_name}
					</h1>
				</Card.Title>
				<Card.Description class="mt-4 text-base">
					{registration.tournament_game.game_name} · {m.registration_detail_heading({
						id: registration.id
					})}
				</Card.Description>
				<div class="mt-6 flex flex-col items-start gap-2">
					<p>{paymentStatusMessage(registration)}</p>
					{#if registration.decision_reason}
						<p class="whitespace-pre-line">
							{m.registration_decision_reason({ reason: registration.decision_reason })}
						</p>
					{/if}
					{#if registration.payment_reference}
						<p class="font-mono-data">
							{m.field_payment_reference()}: {registration.payment_reference}
						</p>
					{/if}
					{#if registration.payment_url && !registration.expired && !['APPROVED', 'REJECTED', 'WITHDRAWN', 'EXPIRED'].includes(registration.status)}
						<a
							class="py-1 font-medium underline"
							href={registration.payment_url}
							target="_blank"
							rel="external noopener noreferrer"
						>
							{m.payment_facebook_cta()}
						</a>
					{/if}
					{#if paymentLink}
						<a
							class="py-1 underline"
							href={resolve(localizeInternalHref(`/registrations/${registration.id}/payment`))}
						>
							{paymentLink}
						</a>
					{/if}
				</div>
			</Card.Header>
			<Card.Content class="bg-muted p-0">
				<dl class="grid gap-px bg-border text-sm">
					<div class="bg-muted p-5">
						<dt class="text-xs text-(--text-muted)">{m.registration_status_label()}</dt>
						<dd class="mt-2">
							<Badge
								variant={registration.status === 'REJECTED' ? 'destructive' : 'outline'}
								class={statusClass(registration.status)}
							>
								{statusLabel(registration.status)}
							</Badge>
						</dd>
					</div>
					<div class="bg-muted p-5">
						<dt class="text-xs text-(--text-muted)">{m.registration_submitted_label()}</dt>
						<dd class="font-mono-data mt-1 text-xs font-semibold">
							<time datetime={registration.submitted_at}>
								{formatDate(registration.submitted_at)}
							</time>
						</dd>
					</div>
					<div class="bg-muted p-5">
						<dt class="text-xs text-(--text-muted)">{m.game_fee()}</dt>
						<dd class="font-mono-data mt-1 text-xs font-semibold">{formatFee()}</dd>
					</div>
				</dl>
			</Card.Content>
		</Card.Root>

		<div class="mt-8 grid gap-8 lg:grid-cols-[minmax(0,1.4fr)_minmax(16rem,0.6fr)]">
			<Card.Root aria-labelledby="registration-roster-heading">
				<Card.Header>
					<Card.Title><h2 id="registration-roster-heading">{m.roster_heading()}</h2></Card.Title>
				</Card.Header>
				<Card.Content class="p-0">
					<ol class="divide-y">
						{#each registration.members as member (member.display_order)}
							<li
								class="grid gap-3 p-4 sm:grid-cols-[4rem_minmax(0,1fr)_minmax(0,0.7fr)_auto] sm:items-center"
							>
								<span class="font-mono-data text-2xl font-semibold text-accent">
									{String(member.display_order).padStart(2, '0')}
								</span>
								<span class="font-semibold">{member.gamer_tag_snapshot}</span>
								{#if member.school_snapshot}
									<span class="text-sm text-(--text-muted)">{member.school_snapshot}</span>
								{/if}
								<div class="flex flex-wrap gap-2">
									<Badge variant="secondary">
										{member.roster_role === 'substitute'
											? m.roster_substitute()
											: m.roster_main_player()}
									</Badge>
									{#if member.is_captain}<Badge variant="outline">{m.roster_captain()}</Badge>{/if}
								</div>
							</li>
						{/each}
					</ol>
				</Card.Content>
			</Card.Root>

			<Card.Root aria-labelledby="registration-status-heading">
				<Card.Header>
					<Card.Title>
						<h2 id="registration-status-heading">
							{m.registration_status_history_heading()}
						</h2>
					</Card.Title>
					<Card.Action><LiveIndicator {live} /></Card.Action>
				</Card.Header>
				<Card.Content><StatusTimeline {registration} /></Card.Content>
			</Card.Root>
		</div>

		{#if !registration.payment_url && registration.payment_required && !registration.payment_due_at && !registration.expired && !['REJECTED', 'WITHDRAWN'].includes(registration.status) && ['UNPAID', 'REJECTED'].includes(registration.payment_state)}
			<div class="mt-8">
				<PaymentAttemptForm
					registrationId={registration.id}
					{userId}
					initialAmount={registration.fee_amount_snapshot}
					initialCurrency={registration.fee_currency_snapshot}
					onSuccess={refreshRegistration}
					onAuthenticationError={() => navigateToSignIn()}
				/>
			</div>
		{/if}
	</article>
{:else}
	<section><ErrorSummary errors={formErrors} /></section>
{/if}
