<script lang="ts">
	import { CalendarDate, parseDate, type DateValue } from '@internationalized/date';
	import { Calendar } from '#lib/components/ui/calendar/index.ts';
	import * as Popover from '#lib/components/ui/popover/index.ts';
	import { Button } from '#lib/components/ui/button/index.ts';
	import { Input } from '#lib/components/ui/input/index.ts';
	import CalendarIcon from '@lucide/svelte/icons/calendar';
	import {
		addDateSlashes,
		dateLocale,
		datePlaceholder,
		formatDateOnly,
		parseDisplayDate
	} from '#lib/time/date-format.ts';
	import * as m from '#lib/paraglide/messages.js';

	let {
		id,
		name,
		value = $bindable(''),
		locale,
		required = false,
		max
	}: {
		id: string;
		name: string;
		value?: string;
		locale: string;
		required?: boolean;
		max?: string;
	} = $props();
	// Most players are students, so an empty calendar opens near their birth year.
	const TYPICAL_BIRTH_MONTH = new CalendarDate(2005, 1, 1);

	let open = $state(false);
	let leftField = $state(false);
	let input = $state<HTMLInputElement | null>(null);
	let text = $state('');
	let previousValue: string | undefined;
	let previousLocale: string | undefined;
	const selected = $derived(value ? parseDate(value) : undefined);
	const maximum = $derived(max ? parseDate(max) : undefined);
	const hintId = $derived(`${id}-format`);
	const parsedText = $derived(parseDisplayDate(text, locale));
	const invalid = $derived(Boolean(text && (!parsedText || (max && parsedText > max))));
	const showError = $derived(invalid && leftField);
	const invalidMessage = $derived(m.date_invalid({ format: datePlaceholder(locale) }));

	$effect(() => {
		// Preserve incomplete typing when the published ISO value is cleared.
		if (value !== previousValue || locale !== previousLocale) {
			text = value ? formatDateOnly(value, locale) : '';
			previousValue = value;
			previousLocale = locale;
		}
	});
	$effect(() => {
		input?.setCustomValidity(invalid ? invalidMessage : '');
	});

	function typeDate(event: Event): void {
		const field = event.currentTarget as HTMLInputElement;
		const deleting = (event as InputEvent).inputType?.startsWith('delete');
		// Correcting a date in the middle must not move the caret or the other parts.
		if (!deleting && field.selectionStart === field.value.length) {
			const completed = addDateSlashes(field.value);
			if (completed !== field.value) field.value = completed;
		}
		text = field.value;
		const parsed = parseDisplayDate(text, locale);
		const next = parsed && (!max || parsed <= max) ? parsed : '';
		previousValue = next;
		value = next;
	}

	function chooseDate(date: DateValue | undefined): void {
		if (!date) return;
		value = date.toString();
		text = formatDateOnly(value, locale);
		previousValue = value;
		open = false;
		input?.focus();
	}
</script>

<div class="flex min-w-0 gap-2">
	<Input
		bind:ref={input}
		{id}
		{required}
		value={text}
		placeholder={datePlaceholder(locale)}
		inputmode="numeric"
		autocomplete="bday"
		aria-invalid={invalid}
		aria-describedby={hintId}
		oninput={typeDate}
		onblur={() => {
			leftField = true;
			if (value) text = formatDateOnly(value, locale);
		}}
	/>
	<input type="hidden" {name} {value} />
	<Popover.Root bind:open>
		<Popover.Trigger>
			{#snippet child({ props })}
				<Button
					{...props}
					type="button"
					variant="outline"
					size="icon"
					class="shrink-0"
					aria-label={m.date_open_calendar()}
				>
					<CalendarIcon aria-hidden="true" />
				</Button>
			{/snippet}
		</Popover.Trigger>
		<Popover.Content class="w-auto max-w-[calc(100vw-2rem)] p-0" align="end">
			<Calendar
				type="single"
				value={selected}
				placeholder={selected ?? TYPICAL_BIRTH_MONTH}
				weekdayFormat={locale === 'vi' ? 'narrow' : 'short'}
				onValueChange={chooseDate}
				maxValue={maximum}
				locale={dateLocale(locale)}
				captionLayout="dropdown"
				class="[--cell-size:--spacing(9)]"
				initialFocus
				labels={{
					previous: m.date_previous_month(),
					next: m.date_next_month(),
					month: m.date_choose_month(),
					year: m.date_choose_year()
				}}
			/>
		</Popover.Content>
	</Popover.Root>
</div>
<span id={hintId} class={showError ? 'text-sm text-destructive' : 'sr-only'}>
	{showError ? invalidMessage : datePlaceholder(locale)}
</span>
