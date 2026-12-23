import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import { createRawSnippet } from 'svelte';
import type { CurrentUser } from '#lib/api/types.ts';
import { assignInternalLocation } from '#lib/auth/navigation.ts';
import * as m from '#lib/paraglide/messages.js';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import AppShell from './AppShell.svelte';

const authStateMock = vi.hoisted(() => ({
	status: 'idle',
	currentUser: null as CurrentUser | null,
	initialize: vi.fn()
}));
const pageStateMock = vi.hoisted(() => ({
	url: new URL('https://usec.test/tournaments')
}));

vi.mock('$app/env/public', () => ({
	PUBLIC_API_BASE_URL: undefined,
	PUBLIC_TURNSTILE_SITE_KEY: undefined
}));
vi.mock('$app/state', () => ({
	page: pageStateMock
}));
vi.mock('#lib/auth/navigation.ts', () => ({ assignInternalLocation: vi.fn() }));
vi.mock('#lib/states/auth-state.svelte.ts', () => ({ authState: authStateMock }));

const children = createRawSnippet(() => ({ render: () => '<p>Page content</p>' }));
const user: CurrentUser = {
	id: 7,
	email: 'thang@example.com',
	first_name: 'Thắng',
	last_name: 'Nguyễn Hữu Quốc',
	institution: {
		id: 7,
		value: '227',
		label: 'University of Science',
		code: 'QST',
		shortName: 'HCMUS',
		eng: 'University of Science',
		type: 'Public',
		location: 'Ho Chi Minh City'
	}
};

function renderShell() {
	return render(AppShell, { children });
}

beforeEach(() => {
	overwriteGetLocale(() => 'en');
	pageStateMock.url = new URL('https://usec.test/tournaments');
	authStateMock.status = 'idle';
	authStateMock.currentUser = null;
	authStateMock.initialize.mockReset().mockResolvedValue(null);
	vi.mocked(assignInternalLocation).mockReset();
});

afterEach(() => {
	overwriteGetLocale(() => 'en');
});

describe('AppShell secondary navigation', () => {
	it('renders a compact public row below the brand header', async () => {
		await renderShell();

		await expect.element(page.getByRole('link', { name: m.nav_tournaments() })).toBeVisible();
		const rules = page.getByText('Rules');
		await expect.element(rules).toBeVisible();
		await expect.element(rules).toHaveAttribute('aria-disabled', 'true');
	});

	it('lets public navigation cells grow with configurable minimum widths', async () => {
		await renderShell();

		const tournaments = page.getByRole('link', { name: m.nav_tournaments() });
		const rules = page.getByText('Rules');
		await expect.element(tournaments).toHaveClass('flex-1');
		await expect.element(rules).toHaveClass('flex-1');
		expect(tournaments.elements()[0].parentElement).toHaveClass('flex-wrap');
		expect(
			(tournaments.elements()[0] as HTMLElement).style.getPropertyValue('--nav-cell-min')
		).toBe('9rem');
		expect((rules.elements()[0] as HTMLElement).style.getPropertyValue('--nav-cell-min')).toBe(
			'7rem'
		);
	});

	it('marks tournament navigation active on prefixed tournament routes', async () => {
		pageStateMock.url = new URL('https://usec.test/en/tournaments/usec-summer-2026');

		await renderShell();

		const tournaments = page.getByRole('link', { name: m.nav_tournaments() });
		await expect.element(tournaments).toHaveAttribute('href', '/en/tournaments');
		await expect.element(tournaments).toHaveAttribute('aria-current', 'page');
	});

	it('renders sign-in, register, and the current language in a radio dropdown without a session', async () => {
		authStateMock.status = 'signed-out';
		await renderShell();

		await expect.element(page.getByRole('link', { name: m.nav_sign_in() })).toBeVisible();
		await expect.element(page.getByRole('link', { name: 'Register' })).toBeVisible();
		const localeTrigger = page.getByRole('button', { name: m.locale_switcher_label() });
		await expect.element(localeTrigger).toHaveTextContent(m.locale_name_en());
		await localeTrigger.click();
		await expect
			.element(page.getByRole('menuitemradio', { name: m.locale_name_en() }))
			.toHaveAttribute('aria-checked', 'true');
		await expect
			.element(page.getByRole('menuitemradio', { name: m.locale_name_vi() }))
			.toHaveAttribute('aria-checked', 'false');
	});

	it('reloads the current page in the chosen language and ignores the current one', async () => {
		overwriteGetLocale(() => 'vi');
		authStateMock.status = 'signed-out';
		pageStateMock.url = new URL('https://usec.test/tournaments?status=open#list');
		await renderShell();
		const localeTrigger = page.getByRole('button', { name: m.locale_switcher_label() });

		await localeTrigger.click();
		await page.getByRole('menuitemradio', { name: m.locale_name_vi() }).click();
		expect(assignInternalLocation).not.toHaveBeenCalled();

		await localeTrigger.click();
		await page.getByRole('menuitemradio', { name: m.locale_name_en() }).click();
		expect(assignInternalLocation).toHaveBeenCalledExactlyOnceWith(
			'/en/tournaments?status=open#list'
		);
	});

	it('uses English name order for the signed-in welcome link', async () => {
		authStateMock.status = 'signed-in';
		authStateMock.currentUser = user;
		authStateMock.initialize.mockResolvedValue(user);
		const { container } = await renderShell();

		await expect
			.element(page.getByRole('link', { name: m.nav_welcome({ name: 'Thắng Nguyễn Hữu Quốc' }) }))
			.toBeVisible();
		await expect.element(page.getByRole('link', { name: m.nav_my_registrations() })).toBeVisible();
		expect(authStateMock.initialize).toHaveBeenCalledOnce();
		expect(container.querySelector('a[href="/auth/sign-in"]')).toBeNull();
		expect(container.querySelector('a[href="/auth/register"]')).toBeNull();
	});

	it('shows a logout link for signed-in users', async () => {
		authStateMock.status = 'signed-in';
		authStateMock.currentUser = user;
		authStateMock.initialize.mockResolvedValue(user);

		await renderShell();

		await expect.element(page.getByRole('link', { name: m.nav_logout() })).toBeVisible();
		expect(page.getByRole('link', { name: m.nav_logout() })).toHaveAttribute(
			'href',
			'/en/auth/logout'
		);
	});

	it('offers the account links in a menu for phones', async () => {
		authStateMock.status = 'signed-in';
		authStateMock.currentUser = user;
		await renderShell();

		await page.getByRole('button', { name: m.nav_account() }).click();
		await expect
			.element(page.getByRole('menuitem', { name: m.nav_profile() }))
			.toHaveAttribute('href', '/en/account/profile');
		await expect
			.element(page.getByRole('menuitem', { name: m.nav_logout() }))
			.toHaveAttribute('href', '/en/auth/logout');
	});

	it('uses Vietnamese name order for the signed-in welcome link', async () => {
		overwriteGetLocale(() => 'vi');
		authStateMock.status = 'signed-in';
		authStateMock.currentUser = user;
		authStateMock.initialize.mockResolvedValue(user);

		await renderShell();

		await expect
			.element(page.getByRole('link', { name: m.nav_welcome({ name: 'Nguyễn Hữu Quốc Thắng' }) }))
			.toBeVisible();
		expect(authStateMock.initialize).toHaveBeenCalledOnce();
	});

	it('renders public account controls from shared signed-out state', async () => {
		authStateMock.status = 'signed-out';
		await renderShell();

		await expect.element(page.getByRole('link', { name: m.nav_sign_in() })).toBeVisible();
		await expect.element(page.getByRole('link', { name: m.nav_register() })).toBeVisible();
	});

	it('keeps account controls unavailable from shared unavailable state', async () => {
		authStateMock.status = 'unavailable';
		const { container } = await renderShell();

		expect(container.querySelector('a[href="/auth/sign-in"]')).toBeNull();
		expect(container.querySelector('a[href="/auth/register"]')).toBeNull();
	});
});
