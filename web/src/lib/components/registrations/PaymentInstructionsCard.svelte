<script lang="ts">
	import type { RegistrationPaymentSession } from '#lib/api/types.ts';
	import * as Alert from '#lib/components/ui/alert/index.ts';
	import { Button } from '#lib/components/ui/button/index.ts';
	import * as Card from '#lib/components/ui/card/index.ts';
	import { formatMoney } from '#lib/money.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import Check from '@lucide/svelte/icons/check';
	import Clock3 from '@lucide/svelte/icons/clock-3';
	import Copy from '@lucide/svelte/icons/copy';
	import Download from '@lucide/svelte/icons/download';
	import QrCode from '@lucide/svelte/icons/qr-code';

	let {
		instructions,
		paymentDueAt,
		remaining,
		copiedLabel,
		copyFailed,
		oncopy,
		ondownload
	}: {
		instructions: RegistrationPaymentSession['instructions'];
		paymentDueAt: string | null;
		remaining: number;
		copiedLabel: string;
		copyFailed: boolean;
		oncopy: (label: string, text: string) => void;
		ondownload: () => void;
	} = $props();

	function formatRemaining(seconds: number): string {
		if (seconds < 60) return m.payment_less_than_minute();
		const totalMinutes = Math.ceil(seconds / 60);
		const hours = Math.floor(totalMinutes / 60);
		const minutes = totalMinutes % 60;
		const units = (value: number, unit: 'hour' | 'minute') =>
			new Intl.NumberFormat(getLocale(), {
				style: 'unit',
				unit,
				unitDisplay: 'short'
			}).format(value);
		return [hours && units(hours, 'hour'), minutes && units(minutes, 'minute')]
			.filter(Boolean)
			.join(' ');
	}
</script>

{#snippet copyButton(label: string, text: string)}
	<Button
		class="shrink-0"
		size="sm"
		variant="outline"
		aria-label={`${m.payment_copy()} ${label}`}
		onclick={() => oncopy(label, text)}
	>
		{#if copiedLabel === label}
			<Check data-icon="inline-start" aria-hidden="true" />{m.payment_copied()}
		{:else}
			<Copy data-icon="inline-start" aria-hidden="true" />{m.payment_copy()}
		{/if}
	</Button>
{/snippet}

{#if paymentDueAt}
	<div class="flex flex-col gap-3 rounded-lg bg-muted/30 p-4 sm:flex-row sm:items-center">
		<span
			class="flex size-10 shrink-0 items-center justify-center rounded-full bg-background text-primary"
			aria-hidden="true"
		>
			<Clock3 class="size-5" />
		</span>
		<div class="flex min-w-0 flex-1 flex-col gap-1">
			<p class="text-xs font-medium text-muted-foreground">{m.payment_deadline()}</p>
			<time class="font-mono-data text-sm font-semibold" datetime={paymentDueAt}>
				{new Date(paymentDueAt).toLocaleString(getLocale())}
			</time>
		</div>
		<p class="font-mono-data text-base font-semibold text-primary" role="timer">
			{m.payment_remaining({ duration: formatRemaining(remaining) })}
		</p>
	</div>
{/if}

<section class="flex min-w-0 flex-col gap-4" aria-labelledby="payment-instructions-heading">
	<div class="flex flex-col gap-1">
		<h3 id="payment-instructions-heading" class="font-heading text-lg font-semibold">
			{m.payment_instructions_heading()}
		</h3>
	</div>
	{#if instructions?.bank_name && instructions.account_number}
		<div class="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_18rem]">
			<div class="flex min-w-0 flex-col gap-4">
				<dl class="grid gap-3 sm:grid-cols-2">
					{#each [[m.payment_bank(), instructions.bank_name], [m.payment_account(), instructions.account_number], [m.payment_holder(), instructions.account_holder], [m.game_fee(), formatMoney(instructions.amount, instructions.currency), String(Number(instructions.amount))]] as [label, value, copied = value] (label)}
						<div class="flex min-w-0 items-start justify-between gap-3 rounded-lg border p-4">
							<div class="min-w-0">
								<dt class="text-xs text-muted-foreground">{label}</dt>
								<dd class="mt-1 font-medium break-all whitespace-pre-wrap">{value}</dd>
							</div>
							{@render copyButton(label, copied)}
						</div>
					{/each}
				</dl>
				<div class="flex min-w-0 flex-col gap-3 rounded-lg border p-4">
					<div>
						<p class="text-xs text-muted-foreground">{m.field_transfer_content()}</p>
						<p class="font-mono-data mt-1 font-semibold wrap-break-word whitespace-pre-wrap">
							{instructions.transfer_content}
						</p>
					</div>
					<div>
						{@render copyButton(m.field_transfer_content(), instructions.transfer_content)}
					</div>
				</div>
				{#if copyFailed}
					<p role="status" class="text-sm font-medium">{m.payment_copy_failed()}</p>
				{/if}
				<p aria-live="polite" class="sr-only">
					{copiedLabel ? `${m.payment_copied()} ${copiedLabel}` : ''}
				</p>
				{#if !instructions.qr_contains_transfer_content}
					<Alert.Root>
						<Alert.Description>{m.payment_qr_fallback()}</Alert.Description>
					</Alert.Root>
				{/if}
			</div>

			{#if instructions.qr_png_data_url}
				<Card.Root size="sm" class="h-fit rounded-xl">
					<Card.Header>
						<div class="flex items-center gap-2">
							<QrCode class="size-4 text-primary" aria-hidden="true" />
							<Card.Title>{m.payment_qr_alt()}</Card.Title>
						</div>
					</Card.Header>
					<Card.Content>
						<img
							class="mx-auto h-auto w-full max-w-64"
							src={instructions.qr_png_data_url}
							alt={m.payment_qr_alt()}
						/>
					</Card.Content>
					<Card.Footer>
						<Button class="w-full" variant="outline" onclick={ondownload}>
							<Download data-icon="inline-start" aria-hidden="true" />{m.payment_qr_download()}
						</Button>
					</Card.Footer>
				</Card.Root>
			{/if}
		</div>
	{:else}
		<p>{m.payment_historical()}</p>
		{#if instructions?.transfer_content}
			<p class="font-mono-data wrap-break-word whitespace-pre-wrap">
				{instructions.transfer_content}
			</p>
		{/if}
	{/if}
</section>
