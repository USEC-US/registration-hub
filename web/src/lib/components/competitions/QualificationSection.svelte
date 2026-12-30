<script lang="ts">
	import type { PublicCompetitionStage } from '#lib/api/types.ts';
	import * as Alert from '#lib/components/ui/alert/index.ts';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { qualificationLabel } from './competition-formatters.ts';

	let { stage }: { stage: PublicCompetitionStage } = $props();
</script>

{#if stage.qualification && stage.format !== 'ROUND_ROBIN'}
	{@const qualification = stage.qualification}
	<section class="flex flex-col gap-4" aria-labelledby="qualification-heading">
		<h2 id="qualification-heading" class="font-heading text-2xl font-semibold">
			{qualification.advance_count === null
				? m.bracket_qualification()
				: stage.tft_rules?.advancement_mode === 'PER_LOBBY'
					? m.bracket_top_n_per_lobby({ count: qualification.advance_count })
					: m.bracket_top_n({ count: qualification.advance_count })}
		</h2>
		<Badge variant="outline" class="w-fit">{qualificationLabel(qualification.state)}</Badge>
		{#if qualification.block_reason}<Alert.Root>
				<Alert.Title>{m.bracket_awaiting_qualification()}</Alert.Title><Alert.Description>
					{m.bracket_awaiting_qualification()}
				</Alert.Description>
			</Alert.Root>{/if}
		{#if qualification.qualifiers.length && stage.format !== 'TFT'}<p>
				{m.bracket_qualifiers({
					names: qualification.qualifiers.map((entry) => entry.display_name).join(', ')
				})}
			</p>{/if}
		{#if qualification.placement_bands.length}<div class="overflow-x-auto">
				<table class="w-full text-sm">
					<thead>
						<tr>
							<th scope="col" class="px-4 py-3 text-left">{m.bracket_placement()}</th><th
								scope="col"
								class="px-4 py-3 text-left"
							>
								{m.bracket_entrant()}
							</th>
						</tr>
					</thead><tbody>
						{#each qualification.placement_bands as band, index (band[0].id)}<tr class="border-t">
								<th scope="row" class="px-4 py-3 text-left">
									{qualification.placement_bands
										.slice(0, index)
										.reduce((count, prior) => count + prior.length, 1)}
								</th><td class="px-4 py-3">
									{band.map((entry) => entry.display_name).join(', ')}
								</td>
							</tr>{/each}
					</tbody>
				</table>
			</div>{/if}
		{#each qualification.cutoff_ties as tie, index (tie.resolution_id ?? `pending-${index}`)}<Alert.Root>
				<Alert.Title>
					{tie.method === 'MANUAL'
						? m.bracket_organizer_decision()
						: tie.method === 'EXTRA_MATCHES'
							? m.bracket_extra_contests()
							: m.bracket_awaiting_qualification()}
				</Alert.Title><Alert.Description>
					{tie.tied_entries.map((entry) => entry.display_name).join(', ')} · {m.bracket_qualifying_places(
						{ count: tie.places }
					)} · {qualificationLabel(tie.state)}
				</Alert.Description>
			</Alert.Root>{/each}
	</section>
{/if}
