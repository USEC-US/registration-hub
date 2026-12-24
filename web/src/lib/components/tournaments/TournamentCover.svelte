<script lang="ts">
	import { cn } from '#lib/utils.ts';
	import * as m from '#lib/paraglide/messages.js';

	interface Props {
		src: string;
		name: string;
		loading?: 'eager' | 'lazy';
		class?: string;
	}

	let { src, name, loading = 'eager', class: className }: Props = $props();
</script>

<figure
	class={cn('relative isolate aspect-video w-full shrink-0 overflow-hidden bg-muted', className)}
>
	<img
		class="absolute inset-0 z-10 size-full object-contain"
		{src}
		alt={m.tournament_cover_alt({ name })}
		{loading}
	/>
	<!-- A blurred copy fills the sides of images that are not 16:9. -->
	<img
		class="absolute inset-0 size-full scale-110 object-cover opacity-50 blur-2xl"
		{src}
		alt=""
		aria-hidden="true"
		{loading}
	/>
</figure>
