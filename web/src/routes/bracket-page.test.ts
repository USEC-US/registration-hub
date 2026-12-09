import { competitionDependency } from '#lib/api/competitions.ts';
import { describe, expect, it, vi } from 'vitest';
import { load } from './tournaments/[slug]/games/[gameId]/bracket/+page';

const snapshot = {
	competition: {
		id: 1,
		competition_revision: 4,
		tournament_game_id: 9,
		tournament_slug: 'summer',
		tournament_name: 'Summer',
		game_name: 'Valorant',
		stages: [
			{
				id: 2,
				sequence: 1,
				draw_state: 'PUBLISHED',
				format: 'DOUBLE_ELIMINATION',
				grand_final_policy: 'NO_RESET',
				groups: [],
				round_robin_rules: null,
				swiss_rules: null,
				swiss_standings: [],
				rounds: [
					{
						section: 'FINALS',
						group_id: null,
						tie_resolution_id: null,
						effective_series_mode: 'BEST_OF',
						resting_entry: null,
						matches: [
							{
								status: 'NOT_REQUIRED',
								slots: [{ source_match_id: 42, source_outcome: 'WINNER' }]
							}
						]
					}
				]
			}
		]
	},
	changes: {
		next: null,
		previous: null,
		results: [],
		competition_revision: 4
	}
};

describe('public bracket loader', () => {
	it('registers a dependency key so realtime nudges can reload the division', async () => {
		const depends = vi.fn();
		await load({
			fetch: vi.fn<typeof fetch>().mockResolvedValue(Response.json({}, { status: 404 })),
			depends,
			params: { slug: 'summer', gameId: '9' }
		} as never);
		expect(depends).toHaveBeenCalledWith(competitionDependency(9));
		depends.mockClear();
		await load({ fetch: vi.fn(), depends, params: { slug: 'summer', gameId: 'nope' } } as never);
		expect(depends).not.toHaveBeenCalled();
	});

	it('loads a consistent published bracket with the SvelteKit fetch', async () => {
		const fetcher = vi
			.fn<typeof fetch>()
			.mockImplementation(async (url) =>
				Response.json(String(url).endsWith('/changes/') ? snapshot.changes : snapshot.competition)
			);

		await expect(
			load({ fetch: fetcher, depends: vi.fn(), params: { slug: 'summer', gameId: '9' } } as never)
		).resolves.toEqual({
			state: 'ready',
			slug: 'summer',
			gameId: 9,
			selectedStageId: 2,
			...snapshot
		});
		expect(fetcher).toHaveBeenCalledTimes(2);
	});

	it('keeps double-elimination fields in ready page data', async () => {
		const fetcher = vi
			.fn<typeof fetch>()
			.mockImplementation(async (url) =>
				Response.json(String(url).endsWith('/changes/') ? snapshot.changes : snapshot.competition)
			);

		const result = await load({
			fetch: fetcher,
			depends: vi.fn(),
			params: { slug: 'summer', gameId: '9' }
		} as never);

		expect(result).toMatchObject({
			state: 'ready',
			competition: {
				stages: [
					{
						grand_final_policy: 'NO_RESET',
						groups: [],
						round_robin_rules: null,
						swiss_rules: null,
						swiss_standings: [],
						rounds: [
							{
								section: 'FINALS',
								group_id: null,
								tie_resolution_id: null,
								effective_series_mode: 'BEST_OF',
								resting_entry: null,
								matches: [
									{
										status: 'NOT_REQUIRED',
										slots: [{ source_match_id: 42, source_outcome: 'WINNER' }]
									}
								]
							}
						]
					}
				]
			}
		});
	});

	it.each([
		['missing bracket', '9'],
		['invalid game id', 'invalid']
	])('uses the unavailable state for %s', async (_name, gameId) => {
		const fetcher = vi
			.fn<typeof fetch>()
			.mockResolvedValue(Response.json({ detail: 'Not found.' }, { status: 404 }));

		await expect(
			load({ fetch: fetcher, depends: vi.fn(), params: { slug: 'summer', gameId } } as never)
		).resolves.toMatchObject({ state: 'unavailable', slug: 'summer' });
	});

	it('does not expose a bracket through the wrong tournament slug', async () => {
		const fetcher = vi
			.fn<typeof fetch>()
			.mockImplementation(async (url) =>
				Response.json(String(url).endsWith('/changes/') ? snapshot.changes : snapshot.competition)
			);

		await expect(
			load({ fetch: fetcher, depends: vi.fn(), params: { slug: 'other', gameId: '9' } } as never)
		).resolves.toEqual({ state: 'unavailable', slug: 'other', gameId: 9 });
	});

	it('shows an explicit refresh state after repeated revision mismatches', async () => {
		const fetcher = vi
			.fn<typeof fetch>()
			.mockImplementation(async (url) =>
				Response.json(
					String(url).endsWith('/changes/')
						? { ...snapshot.changes, competition_revision: 3 }
						: snapshot.competition
				)
			);

		await expect(
			load({ fetch: fetcher, depends: vi.fn(), params: { slug: 'summer', gameId: '9' } } as never)
		).resolves.toEqual({ state: 'refresh', slug: 'summer', gameId: 9 });
		expect(fetcher).toHaveBeenCalledTimes(4);
	});
});

it('selects a requested published stage and otherwise the latest active stage', async () => {
	const multi = structuredClone(snapshot);
	multi.competition.stages = [
		{ ...multi.competition.stages[0], id: 11, sequence: 1, draw_state: 'PUBLISHED' },
		{ ...multi.competition.stages[0], id: 22, sequence: 2, draw_state: 'PUBLISHED' }
	];
	const fetcher = vi
		.fn<typeof fetch>()
		.mockImplementation(async (url) =>
			Response.json(String(url).endsWith('/changes/') ? multi.changes : multi.competition)
		);
	const selected = await load({
		fetch: fetcher,
		depends: vi.fn(),
		params: { slug: 'summer', gameId: '9' },
		url: new URL('https://example.test/bracket?stage=11')
	} as never);
	expect(selected).toMatchObject({ state: 'ready', selectedStageId: 11 });
	const latest = await load({
		fetch: fetcher,
		depends: vi.fn(),
		params: { slug: 'summer', gameId: '9' },
		url: new URL('https://example.test/bracket')
	} as never);
	expect(latest).toMatchObject({ state: 'ready', selectedStageId: 22 });
	const invalid = await load({
		fetch: fetcher,
		depends: vi.fn(),
		params: { slug: 'summer', gameId: '9' },
		url: new URL('https://example.test/bracket?stage=99')
	} as never);
	expect(invalid).toMatchObject({ state: 'unavailable' });
});

it('retains retired stage navigation and lifecycle history without extra requests', async () => {
	const value = structuredClone(snapshot);
	const lifecycle = {
		...value,
		competition: {
			...value.competition,
			ending: null,
			stages: [
				{ ...value.competition.stages[0], id: 11, sequence: 1, lifecycle_state: 'OPEN' },
				{
					...value.competition.stages[0],
					id: 22,
					sequence: 2,
					lifecycle_state: 'RETIRED',
					draw_state: 'AWAITING_REPLACEMENT'
				}
			]
		},
		changes: {
			...value.changes,
			results: [{ revision: 4, kind: 'competition_reopened', retired_draws: [88] }]
		}
	};
	const fetcher = vi
		.fn<typeof fetch>()
		.mockImplementation(async (url) =>
			Response.json(String(url).endsWith('/changes/') ? lifecycle.changes : lifecycle.competition)
		);
	const result = await load({
		fetch: fetcher,
		depends: vi.fn(),
		params: { slug: 'summer', gameId: '9' },
		url: new URL('https://example.test/bracket?stage=22')
	} as never);
	expect(result).toMatchObject({
		state: 'ready',
		selectedStageId: 22,
		competition: { ending: null },
		changes: { results: [{ kind: 'competition_reopened' }] }
	});
	expect(fetcher).toHaveBeenCalledTimes(2);
	expect(
		fetcher.mock.calls.every(([, options]) => !options?.method || options.method === 'GET')
	).toBe(true);
});
