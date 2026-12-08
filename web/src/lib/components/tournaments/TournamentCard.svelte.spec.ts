import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import type { PublicTournament } from '#lib/api/types.ts';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { resolveDisplayTimeZone } from '#lib/time/tournament-time.ts';
import TournamentCard from './TournamentCard.svelte';
import '../../../routes/layout.css';

const displayTimeZone = resolveDisplayTimeZone('Asia/Ho_Chi_Minh');

const tournament: PublicTournament = {
	id: 1,
	name: 'USEC Summer 2026',
	slug: 'usec-summer-2026',
	description: 'A university tournament for HCMUS students.',
	cover_image: null,
	starts_at: '2026-08-15T01:00:00Z',
	ends_at: '2026-08-17T10:00:00Z',
	location: 'HCMUS',
	is_featured: false,
	students_only: false,
	tournament_games: [
		{
			id: 9,
			game_name: 'Valorant',
			game_slug: 'valorant',
			main_roster_size: 5,
			substitute_limit: 0,
			registration_opens_at: '2026-07-20T01:00:00Z',
			registration_closes_at: '2026-08-10T10:00:00Z',
			registration_capacity: 32,
			capacity_remaining: 12,
			fee_amount: '50000.00',
			fee_currency: 'VND',
			registration_state: 'open',
			is_registration_open: true,
			payment_hold_minutes: 60,
			payment_available: true
		}
	]
};

beforeEach(() => {
	overwriteGetLocale(() => 'en');
});

afterEach(() => {
	overwriteGetLocale(() => 'en');
});

describe('TournamentCard', () => {
	it.each(['grid', 'featured'] as const)(
		'renders a 16:9 %s cover with localized alt text',
		async (variant) => {
			const coveredTournament = {
				...tournament,
				cover_image: '/media/tournaments/covers/usec-summer.jpg'
			};
			const { container } = await render(TournamentCard, {
				tournament: coveredTournament,
				displayTimeZone,
				variant
			});
			container.style.width = '1024px';
			const image = container.querySelector('img');

			expect(image).toHaveAttribute('src', coveredTournament.cover_image);
			expect(image).toHaveAttribute('alt', `Cover image for ${coveredTournament.name}`);
			expect(getComputedStyle(image!).objectFit).toBe('contain');
			const frame = image!.parentElement!.getBoundingClientRect();
			expect(frame.width).toBeGreaterThan(0);
			expect(frame.height).toBeCloseTo((frame.width * 9) / 16, 1);
		}
	);

	it('omits the cover image slot when no cover image exists', async () => {
		const { container } = await render(TournamentCard, {
			tournament,
			displayTimeZone,
			variant: 'grid'
		});

		expect(container.querySelector('figure')).toBeNull();
		expect(container.querySelector('img')).toBeNull();
	});

	it('uses a single whole-card link target for the grid card', async () => {
		const { container } = await render(TournamentCard, {
			tournament,
			displayTimeZone,
			variant: 'grid'
		});

		const article = container.querySelector('article');
		const links = article?.querySelectorAll('a');

		expect(links).toHaveLength(1);
		expect(article?.firstElementChild?.tagName).toBe('A');
		await expect
			.element(page.getByRole('link', { name: tournament.name }))
			.toHaveAttribute('href', '/en/tournaments/usec-summer-2026');
	});

	it('lets the grid card date range occupy the full bottom row', async () => {
		const { container } = await render(TournamentCard, {
			tournament,
			displayTimeZone,
			variant: 'grid'
		});
		const metadataCells = [...container.querySelectorAll('dl > div')];
		const datesCell = metadataCells.find(
			(cell) => cell.querySelector('dt')?.textContent === 'Dates'
		);

		expect(datesCell).toHaveClass('col-span-2');
		expect(metadataCells.at(-1)).toBe(datesCell);
	});

	it('keeps date, location, and game-count metadata in the featured card', async () => {
		const { container } = await render(TournamentCard, {
			tournament,
			displayTimeZone,
			variant: 'featured'
		});
		const labels = [...container.querySelectorAll('dt')].map((element) => element.textContent);

		expect(labels).toEqual(['Dates', 'Location', 'Games']);
		expect(container.querySelectorAll('time')).toHaveLength(2);
		expect(container).toMatchTextContent('HCMUS');
		expect(container).toMatchTextContent('1');
	});
});
