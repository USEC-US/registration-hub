<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import {
		getPaymentSession,
		uploadPaymentProof,
		type RegistrationAccessOptions
	} from '#lib/api/registrations.ts';
	import { searchInstitutions } from '#lib/api/institutions.ts';
	import { getTournament } from '#lib/api/tournaments.ts';
	import type { RegistrationPaymentSession } from '#lib/api/types.ts';
	import {
		getRegistrationStorage,
		readDraft,
		writeDraft
	} from '#lib/registrations/browser-storage.ts';
	import { localizeInternalHref } from '#lib/navigation.ts';
	import { formatMoney } from '#lib/money.ts';
	import { paymentStatusMessage } from '#lib/registrations/payment-status.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { Button } from '#lib/components/ui/button/index.ts';
	import * as Card from '#lib/components/ui/card/index.ts';
	import * as Alert from '#lib/components/ui/alert/index.ts';
	import { Separator } from '#lib/components/ui/separator/index.ts';
	import Check from '@lucide/svelte/icons/check';
	import Copy from '@lucide/svelte/icons/copy';
	import RefreshCw from '@lucide/svelte/icons/refresh-cw';
	import PaymentInstructionsCard from './PaymentInstructionsCard.svelte';
	import PaymentProofField from './PaymentProofField.svelte';
	import { downloadPaymentCard } from './payment-qr-card.ts';
	import TurnstileWidget from '#lib/components/forms/TurnstileWidget.svelte';
	import ErrorSummary from '#lib/components/forms/ErrorSummary.svelte';
	import LiveIndicator from '#lib/components/realtime/LiveIndicator.svelte';
	import { createRefetcher, subscribe } from '#lib/realtime/socket.svelte.ts';
	import StatusTimeline from './StatusTimeline.svelte';
	import { formErrorsFrom } from '#lib/forms/api-errors.ts';
	let {
		session,
		authority,
		onupdated
	}: {
		session: RegistrationPaymentSession;
		authority: RegistrationAccessOptions;
		onupdated: (session: RegistrationPaymentSession) => void;
	} = $props();
	let busy = $state(false),
		uploading = $state(false),
		errors = $state<string[]>([]),
		copiedLabel = $state(''),
		copyFailed = $state(false),
		file = $state<File | undefined>(),
		selectionError = $state(''),
		token = $state('');
	let widget = $state<{ reset: () => void } | null>(null);
	let remaining = $state(0),
		atBoundary = $state(false),
		retryAvailable = $state(false),
		storageWarning = $state(false);
	let active = true;
	let baseline = 0,
		serverEpoch = 0,
		refreshedBoundary = false;
	const terminal = $derived(
		session.expired || ['EXPIRED', 'REJECTED', 'WITHDRAWN'].includes(session.registration.status)
	);
	const externalPaymentUrl = $derived(session.registration.payment_url ?? null);
	const actionable = $derived(
		!terminal &&
			!atBoundary &&
			session.can_upload_proof &&
			['UNPAID', 'REJECTED'].includes(session.payment_state)
	);
	$effect(() => {
		const current = session;
		untrack(() => {
			serverEpoch = Date.parse(current.server_now);
			baseline = performance.now();
			refreshedBoundary = false;
			atBoundary = false;
			updateClock();
		});
	});

	function updateClock() {
		if (!session.payment_due_at) {
			remaining = 0;
			return;
		}
		remaining = Math.max(
			0,
			Math.ceil(
				(Date.parse(session.payment_due_at) - (serverEpoch + performance.now() - baseline)) / 1000
			)
		);
		if (remaining === 0 && session.can_upload_proof && !refreshedBoundary) {
			atBoundary = true;
			refreshedBoundary = true;
			void refresh();
		}
	}
	async function refresh() {
		if (!active || busy) return;
		busy = true;
		try {
			const next = await getPaymentSession(session.registration.id, authority);
			if (!active) return;
			onupdated(next);
			errors = [];
		} catch (cause) {
			errors = formErrorsFrom(cause, m.registration_detail_load_failed()).formErrors;
		} finally {
			busy = false;
		}
	}
	let live = $state(false);
	const refetch = createRefetcher(refresh);
	onMount(() => {
		const stopRealtime = subscribe(
			`registration:${session.registration.id}`,
			(event) => {
				if (event.type === 'status') live = event.live;
				else refetch();
			},
			() => authority
		);
		const interval = setInterval(updateClock, 1000);
		const visible = () => {
			if (document.visibilityState === 'visible') void refresh();
		};
		document.addEventListener('visibilitychange', visible);
		return () => {
			active = false;
			stopRealtime();
			clearInterval(interval);
			document.removeEventListener('visibilitychange', visible);
		};
	});
	$effect(() => {
		if (terminal) {
			void getTournament(session.tournament_slug)
				.then((tournament) => {
					if (!active) return;
					const game = tournament.tournament_games.find(
						(g) => g.id === session.registration.tournament_game.id
					);
					retryAvailable = Boolean(
						game?.is_registration_open &&
						(game.capacity_remaining === null || game.capacity_remaining > 0) &&
						(Number(game.fee_amount) === 0 || game.payment_available)
					);
				})
				.catch(() => {
					retryAvailable = false;
				});
		}
	});
	async function copy(label: string, text: string) {
		try {
			await navigator.clipboard.writeText(text);
			copiedLabel = label;
			copyFailed = false;
		} catch {
			copiedLabel = '';
			copyFailed = true;
		}
	}
	async function upload(event: SubmitEvent) {
		event.preventDefault();
		if (!actionable || busy) return;
		if (selectionError || !file) {
			errors = [selectionError || m.payment_evidence_required()];
			return;
		}
		if (!token) {
			errors = [m.turnstile_required()];
			return;
		}
		busy = uploading = true;
		try {
			const form = new FormData();
			form.append('proof_file', file);
			form.append('turnstile_token', token);
			const request = uploadPaymentProof(session.registration.id, form, authority);
			widget?.reset();
			const next = await request;
			if (!active) return;
			file = undefined;
			errors = [];
			onupdated(next);
		} catch (cause) {
			const result = formErrorsFrom(cause, m.registration_submit_failed());
			errors = [...result.formErrors, ...Object.values(result.fieldErrors).flat()];
		} finally {
			busy = uploading = false;
		}
	}
	async function retry() {
		const storage = getRegistrationStorage();
		const existing = readDraft(
			storage.storage,
			session.registration.tournament_game.id,
			Date.now()
		);
		if (existing) {
			errors = [m.payment_retry_existing()];
			return;
		}
		if (!session.saved_submission) return;
		const fields = structuredClone($state.snapshot(session.saved_submission));
		try {
			fields.members = await Promise.all(
				fields.members.map(async (member) => {
					member = { ...member, date_of_birth_snapshot: member.date_of_birth_snapshot ?? '' };
					if (!member.institution_id) return member;
					const label = session.institution_labels[String(member.display_order)] ?? '';
					const choices = await searchInstitutions(label);
					if (choices.some((choice) => choice.id === member.institution_id)) return member;
					const { institution_id, ...identity } = member;
					void institution_id;
					return { ...identity, institution_label: '' };
				})
			);
		} catch {
			errors = [m.registration_submit_failed()];
			return;
		}

		if (!active) return;
		writeDraft(storage.storage, {
			version: 1,
			gameId: fields.tournament_game,
			updatedAt: Date.now(),
			stage: 'details',
			fields,
			institutionLabels: session.institution_labels
		});
		storageWarning = Boolean(storage.persistenceWarning);
		await goto(
			resolve(
				localizeInternalHref(
					`/tournaments/${session.tournament_slug}/games/${fields.tournament_game}/register`
				)
			)
		);
	}
	async function download() {
		const instructions = session.instructions;
		if (!actionable || !instructions?.qr_png_data_url) return;
		try {
			await downloadPaymentCard(instructions, session.registration.id, () => active);
		} catch {
			errors = [m.payment_copy_failed()];
		}
	}
</script>

<div class="flex min-w-0 flex-col gap-6">
	<Card.Root class="rounded-xl py-6" aria-labelledby="payment-panel-heading">
		<Card.Header>
			<div class="flex items-start gap-3">
				<div class="flex min-w-0 flex-col gap-1">
					<Card.Title>
						<h2 id="payment-panel-heading">
							{!terminal && (session.payment_state === 'PENDING' || externalPaymentUrl)
								? m.registration_confirmed_heading()
								: m.payment_page()}
						</h2>
					</Card.Title>
					<Card.Description class="wrap-break-word">
						{m.registration_reference({
							id: session.registration.id
						})}{session.registration.team_name ? ` · ${session.registration.team_name}` : ''}
					</Card.Description>
				</div>
			</div>
		</Card.Header>
		<Card.Content class="flex min-w-0 flex-col gap-6 wrap-break-word">
			<ErrorSummary {errors} />
			{#if storageWarning}<Alert.Root>
					<Alert.Description>{m.stages_storage()}</Alert.Description>
				</Alert.Root>{/if}

			{#if terminal}
				<Alert.Root variant="destructive">
					<Alert.Title>{paymentStatusMessage(session.registration)}</Alert.Title>
					<Alert.Description>
						{#if session.registration.decision_reason}
							<p class="whitespace-pre-line">
								{m.registration_decision_reason({ reason: session.registration.decision_reason })}
							</p>
						{/if}
						<p>{m.payment_terminal_contact()}</p>
						<a class="underline underline-offset-4" href="https://facebook.com/hcmusec">
							{m.registration_contact_organizers()}
						</a>
					</Alert.Description>
				</Alert.Root>
			{:else if session.payment_state === 'PENDING'}
				<Alert.Root role="status">
					<Alert.Title>{m.payment_pending_heading()}</Alert.Title>
					<Alert.Description>
						<p>{m.payment_pending_review()}</p>
						<p>{m.payment_pending_follow_up()}</p>
						<p class="flex flex-wrap gap-x-4 gap-y-1">
							<a href="https://facebook.com/hcmusec">{m.registration_contact_organizers()}</a>
							<a href="mailto:hcmusec@gmail.com">hcmusec@gmail.com</a>
						</p>
					</Alert.Description>
				</Alert.Root>
			{:else if session.registration.status === 'APPROVED' || session.payment_state === 'VERIFIED' || session.payment_state === 'NOT_REQUIRED'}
				<Alert.Root role="status">
					<Alert.Title>{paymentStatusMessage(session.registration)}</Alert.Title>
				</Alert.Root>
			{:else if externalPaymentUrl}
				<section class="flex min-w-0 flex-col gap-4" aria-labelledby="external-payment-heading">
					<h3 id="external-payment-heading" class="font-heading text-lg font-semibold">
						{m.payment_instructions_heading()}
					</h3>
					<p class="text-sm leading-relaxed">
						{m.payment_facebook_note({ id: session.registration.id })}
					</p>
					<dl class="grid gap-3 sm:grid-cols-2">
						<div class="rounded-lg border p-4">
							<dt class="text-xs text-muted-foreground">{m.game_fee()}</dt>
							<dd class="font-mono-data mt-1 font-semibold">
								{formatMoney(
									session.registration.fee_amount_snapshot,
									session.registration.fee_currency_snapshot
								)}
							</dd>
						</div>
						<div class="flex min-w-0 items-start justify-between gap-3 rounded-lg border p-4">
							<div class="min-w-0">
								<dt class="text-xs text-muted-foreground">{m.payment_facebook_transfer_note()}</dt>
								<dd class="font-mono-data mt-1 font-semibold">#{session.registration.id}</dd>
							</div>
							<Button
								class="shrink-0"
								size="sm"
								variant="outline"
								aria-label={`${m.payment_copy()} ${m.payment_facebook_transfer_note()}`}
								onclick={() =>
									copy(m.payment_facebook_transfer_note(), `#${session.registration.id}`)}
							>
								{#if copiedLabel === m.payment_facebook_transfer_note()}
									<Check data-icon="inline-start" aria-hidden="true" />{m.payment_copied()}
								{:else}
									<Copy data-icon="inline-start" aria-hidden="true" />{m.payment_copy()}
								{/if}
							</Button>
						</div>
					</dl>
					{#if copyFailed}
						<p role="status" class="text-sm font-medium">{m.payment_copy_failed()}</p>
					{/if}
					<div>
						<Button href={externalPaymentUrl} target="_blank" rel="external noopener noreferrer">
							{m.payment_facebook_cta()}
						</Button>
					</div>
				</section>
			{/if}

			{#if !terminal && !externalPaymentUrl && session.registration.status !== 'APPROVED' && session.payment_state === 'UNPAID'}
				<p class="font-medium">{m.payment_unpaid()}</p>
			{:else if !terminal && !externalPaymentUrl && session.payment_state === 'REJECTED'}
				<p class="font-medium">{m.payment_proof_rejected()}</p>
			{/if}

			{#if session.replacement_note}
				<Alert.Root>
					<Alert.Title>{m.status_REJECTED()}</Alert.Title>
					<Alert.Description>{session.replacement_note}</Alert.Description>
				</Alert.Root>
			{/if}

			{#if actionable}
				<PaymentInstructionsCard
					instructions={session.instructions}
					paymentDueAt={session.payment_due_at}
					{remaining}
					{copiedLabel}
					{copyFailed}
					oncopy={copy}
					ondownload={download}
				/>

				<Separator />

				<section class="flex flex-col gap-4" aria-labelledby="payment-proof-heading">
					<div class="flex flex-col gap-1">
						<h3 id="payment-proof-heading" class="font-heading text-lg font-semibold">
							{m.payment_attempt_heading()}
						</h3>
						<p class="text-sm text-muted-foreground">{m.payment_attempt_intro()}</p>
					</div>
					<form onsubmit={upload} class="flex flex-col gap-4">
						<!-- Not `busy`: a disabled field silently drops a file picked during a refresh. -->
						<PaymentProofField required disabled={uploading} bind:file bind:selectionError />
						<TurnstileWidget action="payment-proof-submit" bind:this={widget} bind:token />
						<Button type="submit" disabled={busy || Boolean(selectionError)}>
							{uploading ? m.payment_uploading() : m.action_upload_payment_proof()}
						</Button>
					</form>
				</section>
			{/if}

			{#if terminal && retryAvailable}
				<Separator />
				<div class="flex flex-col items-start gap-3">
					<p class="text-sm text-muted-foreground">{m.payment_retry_hint()}</p>
					<Button onclick={retry}>{m.payment_retry()}</Button>
				</div>
			{/if}
		</Card.Content>
		<Card.Footer class="border-t">
			<Button variant="outline" disabled={busy} onclick={refresh}>
				<RefreshCw data-icon="inline-start" aria-hidden="true" />{m.payment_refresh()}
			</Button>
		</Card.Footer>
	</Card.Root>

	<Card.Root class="rounded-xl py-6" aria-labelledby="payment-status-heading">
		<Card.Header>
			<Card.Title><h2 id="payment-status-heading">{m.status_timeline_label()}</h2></Card.Title>
			<Card.Action><LiveIndicator {live} /></Card.Action>
		</Card.Header>
		<Card.Content><StatusTimeline registration={session.registration} /></Card.Content>
	</Card.Root>
</div>
