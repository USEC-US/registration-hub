<script lang="ts">
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import * as m from '#lib/paraglide/messages.js';

	let { live }: { live: boolean } = $props();
</script>

<Badge variant={live ? 'secondary' : 'outline'} role="status" class="text-muted-foreground">
	{live ? m.realtime_live() : m.realtime_reconnecting()}
</Badge>
