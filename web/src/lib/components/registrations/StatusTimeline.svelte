<script lang="ts">
	import { dateLocale, NUMERIC_DATE_OPTIONS } from '#lib/time/date-format.ts';
	import type { RegistrationRead, RegistrationStatus } from '#lib/api/types.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { Badge } from '#lib/components/ui/badge/index.ts';

	interface Props {
		registration: Pick<RegistrationRead, 'status_events'> &
			Partial<Pick<RegistrationRead, 'payment_attempts'>>;
	}

	let { registration }: Props = $props();

	type Entry = { created_at: string; status?: RegistrationStatus };
	const events = $derived<Entry[]>(
		[
			...registration.status_events.map(({ to_status, created_at }) => ({
				created_at,
				status: to_status
			})),
			...(registration.payment_attempts ?? []).map(({ created_at }) => ({ created_at }))
		].sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
	);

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
</script>

{#if events.length > 0}
	<ol class="border-l border-(--line)" aria-label={m.status_timeline_label()}>
		{#each events as event, index (`${event.created_at}-${event.status}-${index}`)}
			<li
				class="relative grid gap-1 pb-6 pl-6 last:pb-0"
				aria-current={index === events.length - 1 ? 'step' : undefined}
			>
				<span
					class="absolute top-1 -left-1.25 size-2.25 border border-primary bg-background"
					aria-hidden="true"
				></span>
				{#if event.status}
					<Badge
						variant={event.status === 'REJECTED' ? 'destructive' : 'outline'}
						class={statusClass(event.status)}
					>
						{statusLabel(event.status)}
					</Badge>
				{:else}
					<span class="text-sm font-medium">{m.status_proof_uploaded()}</span>
				{/if}
				<time class="font-mono-data text-xs text-muted-foreground" datetime={event.created_at}>
					{formatDate(event.created_at)}
				</time>
			</li>
		{/each}
	</ol>
{:else}
	<p class="text-sm text-muted-foreground">{m.status_timeline_empty()}</p>
{/if}
