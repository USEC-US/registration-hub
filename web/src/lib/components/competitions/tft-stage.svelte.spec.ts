import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import type {
	PublicCompetitionEntry,
	PublicCompetitionStage,
	PublicCompetitionTftRotation,
	PublicCompetitionTftStanding
} from '#lib/api/types.ts';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import TftStage from './TftStage.svelte';
import '../../../routes/layout.css';

const entry = (
	id: number,
	name: string,
	status: PublicCompetitionEntry['status'] = 'ACTIVE'
): PublicCompetitionEntry => ({ id, status, seed: id, display_name: name, display_tag: '' });

const ann = entry(1, 'Ann');
const bob = entry(2, 'Bob');
const cid = entry(3, 'Cid');
const mia = entry(4, 'Mia'); // vacated but still active: moved to another lobby
const gus = entry(5, 'Gus', 'WITHDRAWN');
const dan = entry(6, 'Dan', 'DISQUALIFIED');

const standing = (
	rank: number,
	who: PublicCompetitionEntry,
	overrides: Partial<PublicCompetitionTftStanding> = {}
): PublicCompetitionTftStanding => ({
	rank,
	entry: who,
	points: 20 - rank,
	carried_points: 3,
	stage_points: 17 - rank,
	firsts: 1,
	top_fours: 2,
	placements: [1, null],
	status: 'ACTIVE',
	checked: false,
	checkmate_game: null,
	...overrides
});

const game = (number: number, recorded: boolean) => ({
	number,
	recorded,
	placements: recorded
		? [
				{ entry_id: 1, recorded: 1, points: 8 },
				{ entry_id: 2, recorded: 3, points: 6 }
			]
		: []
});

const rotations: PublicCompetitionTftRotation[] = [
	{
		number: 1,
		first_game: 1,
		last_game: 2,
		lobbies: [
			{
				number: 1,
				size: 7,
				missing_top: 1,
				seats: [
					{ seed: 1, entry: ann, vacated: false, standing: 1 },
					{ seed: 2, entry: bob, vacated: false, standing: 2 },
					{ seed: 4, entry: mia, vacated: true, standing: 4 },
					{ seed: 5, entry: gus, vacated: true, standing: 5 }
				],
				games: [game(1, true), game(2, false)]
			},
			{
				number: 2,
				size: 6,
				missing_top: 2,
				seats: [
					{ seed: 3, entry: cid, vacated: false, standing: 3 },
					{ seed: 6, entry: dan, vacated: true, standing: 6 }
				],
				games: [game(1, false), game(2, false)]
			}
		]
	}
];

function tftStage(
	overrides: Partial<PublicCompetitionStage> = {},
	carryPoints = false
): PublicCompetitionStage {
	return {
		lifecycle_state: 'OPEN',
		draw_state: 'PUBLISHED',
		qualification: null,
		id: 2,
		sequence: 1,
		name: 'TFT finals',
		format: 'TFT',
		grand_final_policy: '',
		series_mode: 'BEST_OF',
		default_series_length: 1,
		status: 'IN_PROGRESS',
		published_at: '2026-09-25T01:00:00Z',
		completed_at: null,
		completed_without_champion: false,
		champion: null,
		entries: [ann, bob, cid, mia, gus, dan],
		rounds: [],
		groups: [],
		round_robin_rules: null,
		swiss_rules: null,
		swiss_standings: [],
		tft_rules: {
			game_count: 2,
			reseed_interval: 1,
			placement_method: 'SNAKE',
			points: [8, 7, 6, 5, 4, 3, 2, 1],
			advancement_mode: 'OVERALL',
			advancement_count: 2,
			tiebreak_preset: carryPoints ? 'RIOT' : 'SIMPLE',
			carry_points: carryPoints,
			checkmate_threshold: null
		},
		tft_standings: [
			standing(1, ann, { status: 'QUALIFIED' }),
			standing(2, bob, { status: 'ELIMINATED', placements: [3, 2] }),
			standing(3, cid),
			standing(4, mia),
			standing(5, gus, { status: 'WITHDRAWN' }),
			standing(6, dan, { status: 'DISQUALIFIED' })
		],
		tft_rotations: rotations,
		...overrides
	};
}

beforeEach(() => overwriteGetLocale(() => 'en'));
afterEach(() => overwriteGetLocale(() => 'en'));

describe('TftStage standings', () => {
	it('renders rank, player, points, firsts, top fours, per-game placements and status', async () => {
		const { container } = await render(TftStage, { stage: tftStage() });
		const table = container.querySelector('table')!;
		const headers = Array.from(table.querySelectorAll('thead th'), (th) => th.textContent?.trim());
		expect(headers).toEqual([
			'Rank',
			'Player',
			'Points',
			'1sts',
			'Top 4s',
			'Game 1',
			'Game 2',
			'Status'
		]);
		for (const th of table.querySelectorAll('thead th')) expect(th).toHaveAttribute('scope', 'col');
		const rows = table.querySelectorAll('tbody tr');
		expect(rows).toHaveLength(6);
		expect(rows[0].querySelector('th')).toHaveAttribute('scope', 'row');
		expect(Array.from(rows[0].children, (cell) => cell.textContent?.trim())).toEqual([
			'1',
			'Ann',
			'19',
			'1',
			'2',
			'1',
			'—',
			'Qualified'
		]);
		expect(rows[1].textContent).toContain('Eliminated');
		expect(rows[2].textContent).toContain('Active');
		expect(rows[4].textContent).toContain('Withdrawn');
		expect(rows[5].textContent).toContain('Disqualified');
		expect(container.querySelector('section[aria-labelledby="tft-standings-heading"]')).not.toBe(
			null
		);
		expect(container.querySelector('.overflow-x-auto')).not.toBe(null);
	});

	it('fades the edge of tables that hide columns', async () => {
		const { container } = await render(TftStage, { stage: tftStage() });
		const scroller = container.querySelector<HTMLElement>('.overflow-x-auto')!;
		container.style.width = '1000px';
		await expect.poll(() => getComputedStyle(scroller).maskImage).toBe('none');
		container.style.width = '300px';
		await expect.poll(() => getComputedStyle(scroller).maskImage).toContain('gradient');
	});

	it('has no carried column and no tiebreak note about carry without carry_points', async () => {
		const { container } = await render(TftStage, { stage: tftStage() });
		expect(container.querySelector('table')!.textContent).not.toContain('Carried');
		await expect.element(page.getByText(/Simple tiebreak/)).toBeVisible();
	});

	it('adds a carried column and names the RIOT tiebreak preset when points carry over', async () => {
		const { container } = await render(TftStage, { stage: tftStage({}, true) });
		const headers = Array.from(
			container.querySelector('table')!.querySelectorAll('thead th'),
			(th) => th.textContent?.trim()
		);
		expect(headers).toEqual([
			'Rank',
			'Player',
			'Stage points',
			'Carried',
			'Total',
			'1sts',
			'Top 4s',
			'Game 1',
			'Game 2',
			'Status'
		]);
		// This stage's games sit under Game 1..N next to stage, carried and total points.
		const cells = Array.from(
			container.querySelector('table')!.querySelectorAll('tbody tr')[1].children,
			(cell) => cell.textContent?.trim()
		);
		expect(cells.slice(2, 5)).toEqual(['15', '3', '18']);
		expect(cells.slice(7, 9)).toEqual(['3', '2']);
		await expect.element(page.getByText(/Riot tiebreak/)).toBeVisible();
	});

	it('shows the champion and the qualifiers when present', async () => {
		await render(TftStage, {
			stage: tftStage({
				champion: { id: 1, display_name: 'Ann', display_tag: '' },
				qualification: {
					state: 'RESOLVED',
					advance_count: 2,
					qualifiers: [ann, bob],
					placement_bands: [],
					block_reason: null,
					cutoff_ties: []
				}
			})
		});
		await expect.element(page.getByText('Champion')).toBeVisible();
		await expect.element(page.getByText('Qualifiers: Ann, Bob')).toBeVisible();
	});

	it('shows the no-champion notice when the stage completed without one', async () => {
		await render(TftStage, {
			stage: tftStage({ champion: null, completed_without_champion: true })
		});
		await expect.element(page.getByText('Champion', { exact: true })).toBeVisible();
		await expect.element(page.getByText('No champion', { exact: true })).toBeVisible();
	});
});

describe('TftStage lobbies', () => {
	it('lists each published rotation with games range, seats and recorded placements', async () => {
		const { container } = await render(TftStage, { stage: tftStage() });
		await expect
			.element(page.getByRole('heading', { name: 'Rotation 1 · Games 1–2' }))
			.toBeVisible();
		const lobbies = container.querySelectorAll('section[aria-labelledby^="tft-lobby-"]');
		expect(lobbies).toHaveLength(2);
		await expect.element(page.getByRole('heading', { name: 'Lobby 1' })).toBeVisible();
		const rows = lobbies[0].querySelectorAll('tbody tr');
		// seed, player, standing, game 1, game 2
		expect(Array.from(rows[0].children, (cell) => cell.textContent?.trim())).toEqual([
			'1',
			'Ann',
			'1',
			'1 · 8 pts',
			'—'
		]);
		expect(rows[1].children[3].textContent?.trim()).toBe('3 · 6 pts');
		for (const th of lobbies[0].querySelectorAll('thead th'))
			expect(th).toHaveAttribute('scope', 'col');
	});

	it('explains the missing top placements of short lobbies', async () => {
		await render(TftStage, { stage: tftStage() });
		await expect.element(page.getByText('No 1st place in this lobby')).toBeVisible();
		await expect.element(page.getByText('No 1st or 2nd place in this lobby')).toBeVisible();
	});

	it('keeps vacated seats and labels moved, withdrawn and disqualified entrants', async () => {
		const { container } = await render(TftStage, { stage: tftStage() });
		const seats = Array.from(
			container.querySelectorAll('section[aria-labelledby^="tft-lobby-"] tbody tr')
		);
		expect(seats).toHaveLength(6);
		const labelOf = (name: string) =>
			seats.find((row) => row.textContent?.includes(name))!.textContent;
		expect(labelOf('Mia')).toContain('Moved');
		expect(labelOf('Gus')).toContain('Withdrawn');
		expect(labelOf('Dan')).toContain('Disqualified');
		expect(labelOf('Ann')).not.toMatch(/Moved|Withdrawn|Disqualified/);
	});

	it('renders no lobby section before a rotation is published', async () => {
		const { container } = await render(TftStage, { stage: tftStage({ tft_rotations: [] }) });
		expect(container.querySelector('section[aria-labelledby^="tft-lobby-"]')).toBeNull();
	});
});

describe('TftStage in Vietnamese', () => {
	it('renders the vi strings', async () => {
		overwriteGetLocale(() => 'vi');
		const { container } = await render(TftStage, { stage: tftStage({}, true) });
		const headers = Array.from(container.querySelectorAll('thead th'), (th) =>
			th.textContent?.trim()
		);
		expect(headers.slice(0, 7)).toEqual([
			'Hạng',
			'Người chơi',
			'Điểm giai đoạn',
			'Mang sang',
			'Tổng',
			'Top 1',
			'Top 4'
		]);
		await expect
			.element(page.getByRole('heading', { name: 'Vòng xoay 1 · Trận 1–2' }))
			.toBeVisible();
		await expect.element(page.getByRole('heading', { name: 'Phòng 1' })).toBeVisible();
		expect(container.textContent).toContain('Đã chuyển phòng');
		expect(container.textContent).toContain('Bị loại');
		expect(container.textContent).toContain('Không có hạng 1 trong phòng này');
	});
});

describe('TftStage Checkmate', () => {
	it('marks checked players, the Checkmate winner, and explains the rule', async () => {
		const base = tftStage();
		const { container } = await render(TftStage, {
			stage: tftStage({
				tft_rules: { ...base.tft_rules!, advancement_mode: '', checkmate_threshold: 18 },
				tft_standings: [
					standing(1, ann, { checked: true, checkmate_game: 2 }),
					standing(2, bob, { checked: true }),
					standing(3, cid)
				]
			})
		});
		const rows = container.querySelectorAll('tbody tr');
		expect(rows[0].textContent).toContain('Checkmate · game 2');
		expect(rows[0].textContent).not.toContain('Checked');
		expect(rows[1].textContent).toContain('Checked');
		expect(rows[2].textContent).not.toContain('Checked');
		expect(container.textContent).toContain(
			'a player with at least 18 points is checked and wins by finishing 1st in a later game. If nobody does within 2 games'
		);
	});

	it('says nothing about Checkmate when it is off', async () => {
		const { container } = await render(TftStage, { stage: tftStage() });
		expect(container.textContent).not.toContain('Checkmate');
	});
});
