import { beforeEach, describe, expect, it, vi } from 'vitest';
import { goto } from '$app/navigation';
import { page as appPage } from '$app/state';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import { ApiRequestError } from '#lib/api/client.ts';
import {
	getRegistration,
	listRegistrations,
	submitPaymentAttempt,
	submitRegistration
} from '#lib/api/registrations.ts';
import type {
	CurrentUser,
	PublicTournament,
	PublicTournamentGame,
	RegistrationRead
} from '#lib/api/types.ts';
import { authState } from '#lib/states/auth-state.svelte.ts';
import { replaceInternalLocation } from '#lib/auth/navigation.ts';
import * as m from '#lib/paraglide/messages.js';
import { subscribe, type RealtimeEvent } from '#lib/realtime/socket.svelte.ts';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import RegistrationsPage from './account/registrations/+page.svelte';
import RegistrationDetailPage from './account/registrations/[id]/+page.svelte';

const mockPage = vi.hoisted(() => ({
	url: new URL('https://usec.test/tournaments/usec-summer-2026/games/10/register'),
	params: { id: '33' }
}));
const turnstileTokens = vi.hoisted(() => ({
	'registration-submit': 'registration-submit-token',
	'payment-proof-submit': 'payment-proof-submit-token'
}));
const turnstileDependencies = vi.hoisted(() => ({ reset: vi.fn() }));

vi.mock('$app/env/public', () => ({ PUBLIC_TURNSTILE_SITE_KEY: 'site-key' }));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/state', () => ({ page: mockPage }));
vi.mock('#lib/api/registrations.ts', () => ({
	reservePaymentInstructions: vi.fn().mockResolvedValue({
		token: 'payment-token',
		transfer_content_template: '{participant} thanh toan le phi Summer',
		transfer_content_limit: 100,
		amount: '50000.00',
		currency: 'VND'
	}),
	getPaymentInstructions: vi.fn().mockResolvedValue({
		transfer_content: 'PLAYER thanh toan le phi Summer',
		transfer_content_limit: 100
	}),
	getRegistration: vi.fn(),
	listRegistrations: vi.fn(),
	submitPaymentAttempt: vi.fn(),
	submitRegistration: vi.fn()
}));
// Folding and jitter are covered in socket.test.ts; here every nudge refetches at once.
vi.mock('#lib/realtime/socket.svelte.ts', () => ({
	subscribe: vi.fn(() => vi.fn()),
	createRefetcher: (run: () => Promise<void>) => () => void run()
}));
vi.mock('#lib/states/auth-state.svelte.ts', () => ({
	authState: { initialize: vi.fn(), status: 'signed-in' }
}));
vi.mock('#lib/api/institutions.ts', () => ({ searchInstitutions: vi.fn().mockResolvedValue([]) }));
vi.mock('#lib/auth/navigation.ts', () => ({ replaceInternalLocation: vi.fn() }));

const user = { id: 7 } as CurrentUser;
const game: PublicTournamentGame = {
	id: 10,
	game_name: 'Valorant',
	game_slug: 'valorant',
	main_roster_size: 2,
	substitute_limit: 0,
	registration_opens_at: '2026-07-01T00:00:00Z',
	registration_closes_at: '2026-07-31T00:00:00Z',
	registration_capacity: 16,
	capacity_remaining: 16,
	fee_amount: '50000.00',
	fee_currency: 'VND',
	registration_state: 'open',
	is_registration_open: true,
	payment_hold_minutes: 60,
	payment_available: true,
	bracket_published: true
};
const tournament: PublicTournament = {
	id: 1,
	name: 'USEC Summer 2026',
	slug: 'usec-summer-2026',
	description: '',
	cover_image: null,
	starts_at: null,
	ends_at: null,
	location: 'HCMUS',
	is_featured: false,
	students_only: false,
	tournament_games: [game]
};
const registration: RegistrationRead = {
	id: 33,
	tournament_game: {
		id: game.id,
		tournament_name: tournament.name,
		game_name: game.game_name,
		main_roster_size: game.main_roster_size,
		substitute_limit: game.substitute_limit,
		fee_amount: game.fee_amount,
		fee_currency: game.fee_currency
	},
	team_name: 'Blue Team',
	team_tag: 'BLUE',
	status: 'SUBMITTED',
	fee_amount_snapshot: '50000.00',
	fee_currency_snapshot: 'VND',
	submitted_at: '2026-07-19T00:00:00Z',
	payment_required: true,
	payment_reference: 'USEC23456789AB',
	payment_state: 'UNPAID',
	payment_due_at: null,
	expired: false,
	members: [
		{
			gamer_tag_snapshot: 'captain',
			school_snapshot: 'HCMUS',
			roster_role: 'main',
			is_captain: true,
			display_order: 1
		},
		{
			gamer_tag_snapshot: 'teammate',
			school_snapshot: 'HCMUS',
			roster_role: 'main',
			is_captain: false,
			display_order: 2
		}
	],
	decision_reason: '',
	status_events: [{ to_status: 'SUBMITTED', created_at: '2026-07-19T00:00:00Z' }],
	payment_attempts: []
};

beforeEach(() => {
	sessionStorage.clear();
	overwriteGetLocale(() => 'en');
	mockPage.url = new URL('https://usec.test/tournaments/usec-summer-2026/games/10/register');
	mockPage.params = { id: '33' };
	vi.mocked(goto).mockReset().mockResolvedValue(undefined);
	vi.mocked(authState.initialize).mockReset().mockResolvedValue(user);
	authState.status = 'signed-in';
	vi.mocked(listRegistrations).mockReset().mockResolvedValue([registration]);
	vi.mocked(getRegistration).mockReset().mockResolvedValue(registration);
	vi.mocked(submitRegistration).mockReset().mockResolvedValue(registration);
	vi.mocked(submitPaymentAttempt).mockReset().mockResolvedValue({
		id: 4,
		status: 'PENDING',
		amount: '50000.00',
		currency: 'VND',
		created_at: '2026-07-19T01:00:00Z'
	});
	vi.mocked(replaceInternalLocation).mockReset();
	turnstileDependencies.reset.mockReset();
	turnstileTokens['registration-submit'] = 'registration-submit-token';
	turnstileTokens['payment-proof-submit'] = 'payment-proof-submit-token';
	document.head.querySelectorAll('script[data-turnstile-api]').forEach((script) => script.remove());
	const turnstileScript = document.createElement('script');
	turnstileScript.dataset.turnstileApi = 'true';
	document.head.appendChild(turnstileScript);
	window.turnstile = {
		render: (_container, options) => {
			options.callback(turnstileTokens[options.action as keyof typeof turnstileTokens] ?? '');
			return 'widget-id';
		},
		reset: turnstileDependencies.reset
	};
});

describe('account registration pages', () => {
	it('lists registration snapshots with links to their details', async () => {
		mockPage.url = new URL('https://usec.test/account/registrations');
		const { container } = await render(RegistrationsPage);

		await expect
			.element(page.getByRole('link', { name: `${tournament.name} ${game.game_name}` }))
			.toHaveAttribute('href', '/en/account/registrations/33');
		await expect.element(page.getByText('Submitted', { exact: true }).first()).toBeInTheDocument();
		expect(container.querySelector('[data-slot="card"]')).not.toBeNull();
		expect(container.querySelector('[data-slot="badge"]')).not.toBeNull();
		expect(container.querySelector('a[href="/en/account/registrations/33"]')).not.toBeNull();
		expect(container.textContent).toContain('Payment not received');
		await expect.element(page.getByText(/50,000/)).toBeInTheDocument();
	});

	it.each([
		['list', RegistrationsPage],
		['detail', RegistrationDetailPage]
	])('shows the rejection reason on the %s page', async (_name, component) => {
		const rejected: RegistrationRead = {
			...registration,
			status: 'REJECTED',
			decision_reason: 'Missing student ID'
		};
		vi.mocked(listRegistrations).mockResolvedValue([rejected]);
		vi.mocked(getRegistration).mockResolvedValue(rejected);
		await render(component);

		await expect.element(page.getByText(/The organizers rejected this registration/)).toBeVisible();
		await expect.element(page.getByText('Reason: Missing student ID')).toBeVisible();
	});

	const paymentHref = '/en/registrations/33/payment';
	const linkCases: [string, Partial<RegistrationRead>, string | null][] = [
		['unpaid', {}, 'Registration payment'],
		['rejected proof', { payment_state: 'REJECTED' }, 'Registration payment'],
		['proof under review', { payment_state: 'PENDING' }, null],
		['approved', { status: 'APPROVED', payment_state: 'VERIFIED' }, null],
		['free', { payment_required: false, payment_state: 'NOT_REQUIRED' }, null],
		['rejected', { status: 'REJECTED' }, 'See what you can do next'],
		['expired', { status: 'EXPIRED', expired: true }, 'See what you can do next'],
		['withdrawn', { status: 'WITHDRAWN' }, 'See what you can do next']
	];
	it.each(linkCases)('links a %s entry to the right next page', async (_name, changes, label) => {
		const entry = { ...registration, ...changes };
		vi.mocked(listRegistrations).mockResolvedValue([entry]);
		vi.mocked(getRegistration).mockResolvedValue(entry);
		for (const component of [RegistrationsPage, RegistrationDetailPage]) {
			const { container, unmount } = await render(component);
			await expect.element(page.getByRole('heading', { level: 1 })).toBeInTheDocument();
			await vi.waitFor(() => expect(container.querySelector('[data-slot="card"]')).not.toBeNull());
			// Inside the card, but never inside the link that opens the entry.
			const link = container.querySelector(`[data-slot="card"] a[href="${paymentHref}"]`);
			expect(link?.textContent.trim() ?? null).toBe(label);
			expect(link?.parentElement?.closest('a') ?? null).toBeNull();
			expect(container.querySelectorAll(`a[href="${paymentHref}"]`)).toHaveLength(label ? 1 : 0);
			await unmount();
		}
	});

	it('renders registration detail and refreshes it after payment submission', async () => {
		mockPage.url = new URL('https://usec.test/account/registrations/33');
		const { container } = await render(RegistrationDetailPage);

		await expect.element(page.getByText('teammate')).toBeInTheDocument();
		expect(container.querySelector('[data-slot="card"]')).not.toBeNull();
		expect(container.querySelector('[data-slot="badge"]')).not.toBeNull();
		await expect
			.element(page.getByRole('list', { name: 'Registration status timeline' }))
			.toBeInTheDocument();
		const fileInput = document.querySelector<HTMLInputElement>('input[type="file"]')!;
		const transfer = new DataTransfer();
		transfer.items.add(new File(['proof'], 'proof.png', { type: 'image/png' }));
		fileInput.files = transfer.files;
		fileInput.dispatchEvent(new Event('change', { bubbles: true }));
		await expect
			.element(page.getByLabelText('Transfer content'))
			.toHaveProperty('tagName', 'OUTPUT');
		await page.getByRole('button', { name: 'Upload payment proof' }).click();

		await vi.waitFor(() => expect(getRegistration).toHaveBeenCalledTimes(2));
		expect(submitPaymentAttempt).toHaveBeenCalledWith(
			user.id,
			registration.id,
			expect.any(FormData),
			'payment-proof-submit-token'
		);
		expect(appPage.params.id).toBe('33');
	});

	it('redirects to sign-in when the session ended before a payment submission', async () => {
		mockPage.url = new URL('https://usec.test/account/registrations/33');
		vi.mocked(submitPaymentAttempt).mockRejectedValue(
			new ApiRequestError(401, 'Authentication credentials were not provided.')
		);
		await render(RegistrationDetailPage);

		await expect.element(page.getByLabelText('Transfer content')).toBeInTheDocument();
		const fileInput = document.querySelector<HTMLInputElement>('input[type="file"]')!;
		const transfer = new DataTransfer();
		transfer.items.add(new File(['proof'], 'proof.png', { type: 'image/png' }));
		fileInput.files = transfer.files;
		fileInput.dispatchEvent(new Event('change', { bubbles: true }));
		await expect
			.element(page.getByLabelText('Transfer content'))
			.toHaveProperty('tagName', 'OUTPUT');
		await page.getByRole('button', { name: 'Upload payment proof' }).click();

		await vi.waitFor(() =>
			expect(replaceInternalLocation).toHaveBeenCalledWith(
				'/en/auth/sign-in?redirect=%2Faccount%2Fregistrations%2F33'
			)
		);
	});
});

describe('live account registration page', () => {
	let emit: (event: RealtimeEvent) => void;
	const stop = vi.fn();
	beforeEach(() => {
		mockPage.url = new URL('https://usec.test/account/registrations/33');
		stop.mockReset();
		vi.mocked(subscribe)
			.mockReset()
			.mockImplementation((_topic, onEvent) => {
				emit = onEvent;
				return stop;
			});
	});

	it('sends signed-out visitors to sign in without subscribing', async () => {
		vi.mocked(authState.initialize).mockResolvedValue(null);
		authState.status = 'signed-out';
		await render(RegistrationDetailPage);

		await vi.waitFor(() => expect(replaceInternalLocation).toHaveBeenCalledOnce());
		expect(subscribe).not.toHaveBeenCalled();
		expect(getRegistration).not.toHaveBeenCalled();
	});

	it('shows an error instead of signing out when the server is unreachable', async () => {
		vi.mocked(authState.initialize).mockResolvedValue(null);
		authState.status = 'unavailable';
		await render(RegistrationDetailPage);

		await expect.element(page.getByText(m.registration_detail_load_failed())).toBeVisible();
		expect(replaceInternalLocation).not.toHaveBeenCalled();
	});

	it('subscribes as the signed-in user', async () => {
		const view = await render(RegistrationDetailPage);
		await vi.waitFor(() =>
			expect(subscribe).toHaveBeenCalledWith(
				'registration:33',
				expect.any(Function),
				expect.any(Function)
			)
		);
		const getAuthority = vi.mocked(subscribe).mock.calls[0][2]!;
		expect(getAuthority()).toEqual({ userId: user.id });
		await view.unmount();
		expect(stop).toHaveBeenCalled();
	});

	it.each([{ type: 'changed', topic: 'registration:33' }, { type: 'resync' }] as const)(
		'refetches the registration on $type',
		async (event) => {
			await render(RegistrationDetailPage);
			await vi.waitFor(() => expect(getRegistration).toHaveBeenCalledTimes(1));
			emit(event);
			await vi.waitFor(() => expect(getRegistration).toHaveBeenCalledTimes(2));
		}
	);

	it('shows whether the page is live', async () => {
		await render(RegistrationDetailPage);
		await expect.element(page.getByText('teammate')).toBeInTheDocument();
		await expect.element(page.getByText(m.realtime_reconnecting())).toBeVisible();
		emit({ type: 'status', live: true });
		await expect.element(page.getByText(m.realtime_live(), { exact: true })).toBeVisible();
	});

	it('links to Facebook and hides proof upload when in-app payments are disabled', async () => {
		vi.mocked(authState.initialize).mockResolvedValue(user);
		authState.status = 'signed-in';
		vi.mocked(getRegistration).mockResolvedValue({
			...registration,
			payment_due_at: null,
			payment_url: 'https://www.facebook.com/hcmusec/posts/summer-payment'
		});
		await render(RegistrationDetailPage);
		await expect
			.element(page.getByRole('link', { name: 'Open payment post on Facebook' }))
			.toHaveAttribute('href', 'https://www.facebook.com/hcmusec/posts/summer-payment');
		await expect
			.element(page.getByRole('button', { name: 'Upload payment proof' }))
			.not.toBeInTheDocument();
	});
});
