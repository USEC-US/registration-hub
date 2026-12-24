import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import type { PublicTournament } from '#lib/api/types.ts';
import * as m from '#lib/paraglide/messages.js';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { resolveDisplayTimeZone } from '#lib/time/tournament-time.ts';
import HomePage from './+page.svelte';
import TournamentListPage from './tournaments/+page.svelte';
import TournamentDetailPage from './tournaments/[slug]/+page.svelte';
import './layout.css';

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
			payment_available: true,
			bracket_published: true
		}
	]
};

const displayTimeZone = resolveDisplayTimeZone('Asia/Ho_Chi_Minh');

function makeTournament(overrides: Partial<PublicTournament>): PublicTournament {
	return {
		...tournament,
		id: overrides.id ?? tournament.id,
		name: overrides.name ?? tournament.name,
		slug: overrides.slug ?? tournament.slug,
		description: overrides.description ?? tournament.description,
		cover_image: overrides.cover_image ?? tournament.cover_image,
		starts_at: overrides.starts_at ?? tournament.starts_at,
		ends_at: overrides.ends_at ?? tournament.ends_at,
		location: overrides.location ?? tournament.location,
		is_featured: overrides.is_featured ?? tournament.is_featured,
		tournament_games: overrides.tournament_games ?? tournament.tournament_games
	};
}

beforeEach(() => {
	overwriteGetLocale(() => 'en');
});

afterEach(() => {
	overwriteGetLocale(() => 'en');
});

describe('public tournament pages', () => {
	it('renders the localized home chrome and real tournament data', async () => {
		await render(HomePage, { data: { tournaments: [tournament], displayTimeZone }, params: {} });

		await expect
			.element(
				page.getByRole('heading', {
					level: 1,
					name: `${m.home_welcome_title()} ${m.home_welcome_title_accent()}`
				})
			)
			.toBeInTheDocument();
		await expect
			.element(page.getByRole('heading', { level: 3, name: tournament.name }))
			.toBeInTheDocument();
		expect(document.title).toBe('University of Science Esports Club');
	});

	it('spotlights the first tournament, since the API puts finished ones last', async () => {
		const tournaments = [
			makeTournament({
				id: 1,
				name: 'Upcoming Cup',
				slug: 'upcoming-cup',
				cover_image: '/media/tournaments/covers/featured.jpg'
			}),
			makeTournament({ id: 2, name: 'Campus Clash', slug: 'campus-clash' }),
			makeTournament({ id: 3, name: 'Spring Arena', slug: 'spring-arena', is_featured: true }),
			makeTournament({ id: 4, name: 'Fourth Tournament', slug: 'fourth-tournament' })
		];

		const { container } = await render(HomePage, {
			data: { tournaments, displayTimeZone },
			params: {}
		});

		expect(container.querySelectorAll('article')).toHaveLength(1);
		expect(getComputedStyle(container.querySelector('.spotlight-art img')!).objectFit).toBe(
			'contain'
		);
		await expect.element(page.getByRole('link', { name: 'Upcoming Cup' })).toBeVisible();
		expect(page.getByRole('link', { name: 'Campus Clash' }).elements()).toHaveLength(0);
		expect(page.getByRole('link', { name: 'Spring Arena' }).elements()).toHaveLength(0);
		expect(page.getByRole('link', { name: 'Fourth Tournament' }).elements()).toHaveLength(0);
		await expect
			.element(page.getByRole('link', { name: 'See all tournaments' }))
			.toHaveAttribute('href', '/en/tournaments');
	});

	it('renders a localized empty state without fabricated tournament cards', async () => {
		overwriteGetLocale(() => 'vi');
		await render(HomePage, { data: { tournaments: [], displayTimeZone }, params: {} });
		await render(TournamentListPage, { data: { tournaments: [], displayTimeZone }, params: {} });

		expect(page.getByText('Hiện không có giải đấu nào được công bố.').elements()).toHaveLength(2);
		expect(page.getByText('Hãy quay lại sau để xem các giải đấu sắp tới.').elements()).toHaveLength(
			2
		);
		expect(page.getByRole('article').elements()).toHaveLength(0);
	});

	it('renders the direct tournament index heading and semantic card hierarchy', async () => {
		await render(TournamentListPage, {
			data: { tournaments: [tournament], displayTimeZone },
			params: {}
		});

		await expect
			.element(page.getByRole('heading', { level: 1, name: 'Published tournaments' }))
			.toBeInTheDocument();
		await expect
			.element(page.getByRole('heading', { level: 2, name: tournament.name }))
			.toBeInTheDocument();
	});

	it('renders all published tournaments in a responsive listing grid once each', async () => {
		const tournaments = [
			makeTournament({ id: 1, name: 'Featured Cup', slug: 'featured-cup', is_featured: true }),
			makeTournament({ id: 2, name: 'Campus Clash', slug: 'campus-clash' }),
			makeTournament({ id: 3, name: 'Spring Arena', slug: 'spring-arena' })
		];

		const { container } = await render(TournamentListPage, {
			data: { tournaments, displayTimeZone },
			params: {}
		});
		const listing = container.querySelector('section[aria-label="Published tournaments"]');

		expect(listing).toHaveClass('grid', 'grid-cols-1', 'md:grid-cols-2', 'xl:grid-cols-3');
		expect(container.querySelectorAll('article')).toHaveLength(3);
		for (const item of tournaments) {
			expect(page.getByRole('link', { name: item.name }).elements()).toHaveLength(1);
		}
	});

	it('uses the wide featured treatment before compact listing cards', async () => {
		const tournaments = [
			makeTournament({ id: 1, name: 'Featured Cup', slug: 'featured-cup', is_featured: true }),
			makeTournament({ id: 2, name: 'Campus Clash', slug: 'campus-clash' })
		];

		const { container } = await render(TournamentListPage, {
			data: { tournaments, displayTimeZone },
			params: {}
		});
		const articles = [...container.querySelectorAll('article')];

		expect(articles[0]).toHaveClass('col-span-full');
		expect(articles[0]).toMatchTextContent('Featured Cup');
		expect(articles[1]).not.toHaveClass('col-span-full');
		expect(articles[1]).toMatchTextContent('Campus Clash');
	});

	it('uses the full bottom metadata row for the longer Dates datum', async () => {
		const { container } = await render(TournamentListPage, {
			data: { tournaments: [tournament], displayTimeZone },
			params: {}
		});
		const datesTerm = [...container.querySelectorAll('dt')].find(
			(element) => element.textContent === 'Dates'
		);

		expect(datesTerm?.parentElement).toHaveClass('col-span-2');
	});
	it('keeps explanatory tournament-list prose in the body typeface', async () => {
		const { container } = await render(TournamentListPage, {
			data: { tournaments: [tournament], displayTimeZone },
			params: {}
		});
		const note = [...container.querySelectorAll('p')].find((element) =>
			element.textContent?.includes('Availability, fees, and registration windows')
		);

		expect(note).toBeDefined();
		expect(note).not.toHaveClass('font-mono-data');
	});
	it('describes a blank tournament location as unannounced instead of online', async () => {
		overwriteGetLocale(() => 'vi');
		const tournamentWithoutLocation = { ...tournament, location: '' };

		await render(TournamentListPage, {
			data: { tournaments: [tournamentWithoutLocation], displayTimeZone },
			params: {}
		});
		await render(TournamentDetailPage, {
			data: { tournament: tournamentWithoutLocation, displayTimeZone },
			params: { slug: tournament.slug }
		});

		expect(page.getByText('Đang cập nhật...', { exact: true }).elements()).toHaveLength(2);
		expect(page.getByText('Trực tuyến').elements()).toHaveLength(0);
	});
	it('renders the tournament cover image on the detail page when present', async () => {
		const coveredTournament = makeTournament({
			cover_image: '/media/tournaments/covers/usec-summer.jpg'
		});
		const { container } = await render(TournamentDetailPage, {
			data: { tournament: coveredTournament, displayTimeZone },
			params: { slug: coveredTournament.slug }
		});
		const image = container.querySelector('header img');

		await expect
			.element(page.getByRole('img', { name: `Cover image for ${coveredTournament.name}` }))
			.toBeVisible();
		expect(image).toHaveAttribute('src', coveredTournament.cover_image);
		expect(getComputedStyle(image!).objectFit).toBe('contain');
		container.style.width = '1024px';
		const frame = image!.parentElement!.getBoundingClientRect();
		expect(frame.width).toBeGreaterThan(0);
		// Tall enough to see, short enough to leave the name on the first screen.
		expect(frame.height).toBe(320);
	});
	it('shows formatted descriptions as formatting and keeps tags out of the page meta', async () => {
		const formatted = makeTournament({
			description:
				'<h1>Rules</h1><ul><li>Bring a <strong>student card</strong></li></ul><a href="https://example.com/a">Q&amp;A</a>'
		});
		const { container } = await render(TournamentDetailPage, {
			data: { tournament: formatted, displayTimeZone },
			params: { slug: formatted.slug }
		});
		const item = container.querySelector('header li')!;
		expect(item.closest('p')).toBeNull();
		expect(getComputedStyle(item.parentElement!).listStyleType).toBe('disc');
		expect(getComputedStyle(container.querySelector('header a')!).textDecorationLine).toBe(
			'underline'
		);
		expect(document.querySelector('meta[name="description"]')).toHaveAttribute(
			'content',
			'Rules Bring a student card Q&A'
		);

		// Cards and the home page show it as plain text: they are links themselves.
		for (const component of [TournamentListPage, HomePage]) {
			const view = await render(component, {
				data: { tournaments: [formatted], displayTimeZone },
				params: {}
			});
			expect(view.container).toMatchTextContent('Rules Bring a student card Q&A');
			expect(view.container.querySelector('a a, a[href="https://example.com/a"]')).toBeNull();
			await view.unmount();
		}
	});
	it('hides the bracket link until a bracket is published', async () => {
		const games = [
			{ ...tournament.tournament_games[0], id: 1, bracket_published: false },
			{ ...tournament.tournament_games[0], id: 2, bracket_published: true }
		];
		const { container } = await render(TournamentDetailPage, {
			data: { tournament: { ...tournament, tournament_games: games }, displayTimeZone },
			params: { slug: tournament.slug }
		});
		expect(
			[...container.querySelectorAll('a[href$="/bracket"]')].map((link) =>
				link.getAttribute('href')
			)
		).toEqual(['/en/tournaments/usec-summer-2026/games/2/bracket']);
		const register = container.querySelector('a[href$="/games/1/register"]')!;
		expect(register.getBoundingClientRect().height).toBeGreaterThanOrEqual(36);
		expect(register).toHaveClass('bg-primary');
	});
	it('keeps UTC values in semantic times and formats them in the merged display zone', async () => {
		const boundaryTournament = {
			...tournament,
			starts_at: '2026-08-15T01:00:00Z',
			ends_at: '2026-08-15T02:00:00Z',
			tournament_games: [
				{
					...tournament.tournament_games[0],
					registration_opens_at: '2026-08-15T03:00:00Z',
					registration_closes_at: '2026-08-15T04:00:00Z'
				}
			]
		};
		const viewerTimeZone = resolveDisplayTimeZone('America/New_York');

		const card = await render(TournamentListPage, {
			data: { tournaments: [boundaryTournament], displayTimeZone: viewerTimeZone },
			params: {}
		});
		const cardTimes = [...card.container.querySelectorAll('time')];
		expect(cardTimes.map((element) => element.dateTime)).toEqual([
			boundaryTournament.starts_at,
			boundaryTournament.ends_at
		]);
		expect(cardTimes[0]).toHaveTextContent('08/14/2026');

		const detail = await render(TournamentDetailPage, {
			data: { tournament: boundaryTournament, displayTimeZone: viewerTimeZone },
			params: { slug: boundaryTournament.slug }
		});
		const detailTimes = [...detail.container.querySelectorAll('time')];
		expect(detailTimes.map((element) => element.dateTime)).toEqual([
			boundaryTournament.starts_at,
			boundaryTournament.ends_at,
			boundaryTournament.tournament_games[0].registration_opens_at,
			boundaryTournament.tournament_games[0].registration_closes_at
		]);
		expect(detailTimes[0]).toHaveTextContent('08/14/2026, 9:00 PM EDT');
		expect(detailTimes[2]).toHaveTextContent('08/14/2026, 11:00 PM EDT');
	});
	it('renders tournament metadata, configured games, and an open registration action', async () => {
		const { container } = await render(TournamentDetailPage, {
			data: { tournament, displayTimeZone },
			params: { slug: tournament.slug }
		});

		await expect
			.element(page.getByRole('heading', { level: 2, name: tournament.name }))
			.toBeInTheDocument();
		await expect.element(page.getByText('valorant', { exact: true })).not.toBeInTheDocument();
		await expect.element(page.getByText(tournament.description)).toBeInTheDocument();
		await expect
			.element(page.getByRole('heading', { level: 2, name: m.configured_games_heading() }))
			.toBeInTheDocument();
		await expect
			.element(page.getByRole('heading', { level: 3, name: 'Valorant' }))
			.toBeInTheDocument();
		await expect
			.element(page.getByRole('link', { name: 'Register' }))
			.toHaveAttribute('href', '/en/tournaments/usec-summer-2026/games/9/register');
		expect(container.querySelectorAll('time[datetime]')).toHaveLength(4);
		expect(document.title).toBe(`${tournament.name} · University of Science Esports Club`);
	});

	it('keeps configured not-open, full, and closed games visible without Register links', async () => {
		const unavailableGames = (
			[
				['not_open', 'Upcoming game'],
				['full', 'Full game'],
				['closed', 'Closed game']
			] as const
		).map(([registration_state, game_name], index) => ({
			...tournament.tournament_games[0],
			id: 20 + index,
			game_name,
			game_slug: `game-${index}`,
			registration_state,
			is_registration_open: false
		}));

		await render(TournamentDetailPage, {
			data: {
				tournament: { ...tournament, tournament_games: unavailableGames },
				displayTimeZone
			},
			params: { slug: tournament.slug }
		});

		for (const game of unavailableGames) {
			await expect
				.element(page.getByRole('heading', { level: 3, name: game.game_name }))
				.toBeInTheDocument();
		}
		expect(page.getByRole('link', { name: 'Register' }).elements()).toHaveLength(0);
		expect(page.getByText('Not open', { exact: true }).elements()).toHaveLength(2);
		expect(page.getByText('Full', { exact: true }).elements()).toHaveLength(2);
		expect(page.getByText('Closed', { exact: true }).elements()).toHaveLength(2);
	});
	it('keeps open games visibly actionable on the detail page', async () => {
		await render(TournamentDetailPage, {
			data: { tournament, displayTimeZone },
			params: { slug: tournament.slug }
		});

		expect(page.getByText('Open', { exact: true }).elements()).toHaveLength(1);
		await expect
			.element(page.getByRole('link', { name: 'Register' }))
			.toHaveAttribute('href', '/en/tournaments/usec-summer-2026/games/9/register');
	});
	it('shows a localized empty game state and no registration action', async () => {
		overwriteGetLocale(() => 'vi');
		await render(TournamentDetailPage, {
			data: { tournament: { ...tournament, tournament_games: [] }, displayTimeZone },
			params: { slug: tournament.slug }
		});

		await expect
			.element(page.getByText('Giải đấu này chưa có nội dung thi đấu.'))
			.toBeInTheDocument();
		expect(page.getByRole('link', { name: 'Đăng ký' }).elements()).toHaveLength(0);
	});
});
