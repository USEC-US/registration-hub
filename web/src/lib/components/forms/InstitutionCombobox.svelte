<script lang="ts">
	import { onDestroy, onMount } from 'svelte';
	import { searchInstitutions } from '#lib/api/institutions.ts';
	import type { Institution, InstitutionChoice } from '#lib/api/types.ts';
	import * as Field from '#lib/components/ui/field/index.ts';
	import { Input } from '#lib/components/ui/input/index.ts';
	import * as Popover from '#lib/components/ui/popover/index.ts';
	import * as Command from '#lib/components/ui/command/index.ts';
	import { Spinner } from '#lib/components/ui/spinner/index.ts';
	import * as m from '#lib/paraglide/messages.js';

	interface Props {
		choice?: InstitutionChoice;
		error?: string;
		initialLabel?: string;
		required?: boolean;
		onlabel?: (label: string) => void;
	}

	// This binding publishes selections to the parent; it is intentionally write-only here.
	let {
		choice = $bindable(),
		error,
		initialLabel = '',
		required = false,
		onlabel
	}: Props = $props();

	let inputEl = $state<HTMLInputElement | null>(null);
	let inputValue = $state('');
	let results = $state<Institution[]>([]);
	let loading = $state(false);
	let commandValue = $state('');
	let suppressed = $state(false);
	/** False while the text matches no choice, so it would be lost on submit. */
	let confirmed = $state(true);
	let left = $state(false);
	/** Query that `results` reflects, or null while stale/not yet searched. */
	let searchedQuery = $state<string | null>(null);
	let requestId = 0;
	let debounceTimer: ReturnType<typeof setTimeout> | undefined;

	const inputId = $props.id();
	const listboxId = `${inputId}-results`;
	const errorId = `${inputId}-error`;
	const noticeId = `${inputId}-notice`;

	const query = $derived(inputValue.trim());
	const activeIndex = $derived(
		results.findIndex((institution) => String(institution.id) === commandValue)
	);
	const hasContent = $derived(
		loading || results.length > 0 || (query.length > 0 && searchedQuery === query)
	);
	const panelOpen = $derived(!suppressed && hasContent);
	const unconfirmed = $derived(!confirmed && query.length > 0);

	$effect(() => {
		inputEl?.setCustomValidity(unconfirmed ? m.institution_unconfirmed() : '');
	});

	onMount(() => {
		inputValue = initialLabel;
	});

	function focusNextField(current: HTMLElement): void {
		const root = current.closest('form') ?? document.body;
		const focusable = Array.from(
			root.querySelectorAll<HTMLElement>(
				'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
			)
		).filter((el) => el.getClientRects().length > 0);
		const index = focusable.indexOf(current);
		if (index === -1) return;
		focusable[index + 1]?.focus();
	}

	function resetSearchState(): void {
		if (debounceTimer) clearTimeout(debounceTimer);
		requestId += 1;
		results = [];
		loading = false;
		searchedQuery = null;
		commandValue = '';
	}

	function confirm(next: InstitutionChoice, label: string): void {
		choice = next;
		onlabel?.(label);
		inputValue = label;
		resetSearchState();
		suppressed = true;
		confirmed = true;
	}

	function chooseInstitution(institution: Institution): void {
		confirm({ institution_id: institution.id }, institution.label);
		if (inputEl) focusNextField(inputEl);
	}

	function chooseCustomLabel(): void {
		const label = inputValue.trim();
		if (!label) return;
		confirm({ institution_label: label }, label);
		if (inputEl) focusNextField(inputEl);
	}

	function fold(value: string): string {
		return value
			.normalize('NFD')
			.replace(/\p{M}/gu, '')
			.replace(/đ/gi, 'd')
			.replace(/\s+/g, ' ')
			.trim()
			.toLowerCase();
	}

	/** Once the player has left the field, picks the only result with exactly this name. */
	function chooseExactMatch(): void {
		if (!left || !unconfirmed || searchedQuery !== query) return;
		const matches = results.filter((institution) =>
			[institution.label, institution.shortName, institution.code].some(
				(name) => name && fold(name) === fold(query)
			)
		);
		if (matches.length === 1) confirm({ institution_id: matches[0].id }, matches[0].label);
	}

	async function search(q: string): Promise<void> {
		const currentRequest = ++requestId;
		if (!q) {
			results = [];
			loading = false;
			searchedQuery = null;
			return;
		}

		loading = true;
		try {
			const nextResults = await searchInstitutions(q);
			if (currentRequest !== requestId) return;
			results = nextResults;
			searchedQuery = q;
			commandValue = '';
		} catch {
			if (currentRequest !== requestId) return;
			results = [];
			searchedQuery = q;
		} finally {
			if (currentRequest === requestId) {
				loading = false;
				chooseExactMatch();
			}
		}
	}

	function handleInput(): void {
		choice = undefined;
		confirmed = false;
		suppressed = false;
		const q = inputValue.trim();
		if (debounceTimer) clearTimeout(debounceTimer);
		requestId += 1;
		results = [];
		searchedQuery = null;
		commandValue = '';
		loading = Boolean(q);
		debounceTimer = setTimeout(() => void search(q), 200);
	}

	function handleFocus(): void {
		suppressed = false;
		left = false;
	}

	function handleBlur(event: FocusEvent): void {
		// Pressing a result moves focus into the panel first.
		const target = event.relatedTarget;
		if (target instanceof Element) {
			if (target.closest('[data-slot="popover-content"]')) return;
			suppressed = true;
		}
		left = true;
		chooseExactMatch();
	}

	function handleKeydown(event: KeyboardEvent): void {
		if (event.key === 'ArrowDown' && results.length > 0) {
			event.preventDefault();
			const next = Math.min(activeIndex + 1, results.length - 1);
			commandValue = String(results[next]?.id ?? '');
		} else if (event.key === 'ArrowUp' && results.length > 0) {
			event.preventDefault();
			const next = Math.max(activeIndex - 1, 0);
			commandValue = String(results[next]?.id ?? '');
		} else if (event.key === 'Enter' && activeIndex >= 0 && results[activeIndex]) {
			event.preventDefault();
			chooseInstitution(results[activeIndex]);
		} else if (event.key === 'Escape') {
			resetSearchState();
			suppressed = true;
			inputEl?.blur();
		}
	}

	function getOpen(): boolean {
		return panelOpen;
	}

	function setOpen(next: boolean): void {
		if (!next) suppressed = true;
	}

	onDestroy(() => {
		if (debounceTimer) clearTimeout(debounceTimer);
	});
</script>

{#snippet useCustom()}
	<button
		type="button"
		class="text-left text-sm font-semibold text-primary underline-offset-4 hover:underline focus-visible:outline focus-visible:outline-offset-2 focus-visible:outline-ring"
		onclick={chooseCustomLabel}
	>
		{m.institution_use_custom({ label: query })}
	</button>
{/snippet}

<Field.Field data-invalid={error ? true : undefined}>
	<Field.Label for={inputId}>{m.field_institution()}</Field.Label>
	<Input
		bind:ref={inputEl}
		id={inputId}
		name="institution"
		{required}
		maxlength={255}
		autocomplete="organization"
		placeholder={m.institution_search_placeholder()}
		bind:value={inputValue}
		oninput={handleInput}
		onkeydown={handleKeydown}
		onfocus={handleFocus}
		onblur={handleBlur}
		role="combobox"
		aria-autocomplete="list"
		aria-controls={listboxId}
		aria-expanded={panelOpen}
		aria-activedescendant={activeIndex >= 0 ? `${listboxId}-${activeIndex}` : undefined}
		aria-describedby={error ? errorId : unconfirmed && left ? noticeId : undefined}
		aria-invalid={error ? 'true' : undefined}
	/>
	<Popover.Root bind:open={getOpen, setOpen}>
		<Popover.Content
			customAnchor={inputEl}
			align="start"
			sideOffset={4}
			trapFocus={false}
			onOpenAutoFocus={(event) => event.preventDefault()}
			onCloseAutoFocus={(event) => event.preventDefault()}
			class="w-(--bits-popover-anchor-width) p-0"
		>
			<Command.Root shouldFilter={false} bind:value={commandValue} class="rounded-md! p-1">
				{#if loading}
					<div class="flex items-center gap-2 px-3 py-2 text-sm text-muted-foreground">
						<Spinner class="size-4" />
						{m.institution_searching()}
					</div>
				{:else if results.length > 0}
					<Command.List id={listboxId}>
						{#each results as institution, index (institution.id)}
							<Command.Item
								id={`${listboxId}-${index}`}
								value={String(institution.id)}
								class="flex-col items-start gap-0.5"
								onSelect={() => chooseInstitution(institution)}
							>
								<span class="font-semibold">{institution.label}</span>
								{#if institution.shortName || institution.code || institution.location}
									<span class="text-xs text-muted-foreground">
										{[institution.shortName, institution.code, institution.location]
											.filter(Boolean)
											.join(' · ')}
									</span>
								{/if}
							</Command.Item>
						{/each}
					</Command.List>
				{:else}
					<div class="flex flex-wrap items-center justify-between gap-3 p-2">
						<p class="text-sm text-muted-foreground">{m.institution_no_matches()}</p>
						{@render useCustom()}
					</div>
				{/if}
			</Command.Root>
		</Popover.Content>
	</Popover.Root>
	{#if unconfirmed && left && !panelOpen}
		<div id={noticeId} role="status" class="flex flex-col items-start gap-1 text-sm">
			<p>{m.institution_unconfirmed()}</p>
			{@render useCustom()}
		</div>
	{/if}
	{#if error}
		<Field.Error id={errorId}>{error}</Field.Error>
	{/if}
</Field.Field>
