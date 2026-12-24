import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { goto } from '$app/navigation';
import { match } from '$app/paths';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import { ApiRequestError } from '#lib/api/client.ts';
import { startSignIn, updateCurrentUser } from '#lib/api/auth.ts';
import { searchInstitutions } from '#lib/api/institutions.ts';
import type { CurrentUser, Institution } from '#lib/api/types.ts';
import { assignInternalLocation } from '#lib/auth/navigation.ts';
import * as m from '#lib/paraglide/messages.js';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import ProfilePage from './account/profile/+page.svelte';
import LogoutPage from './auth/logout/+page.svelte';
import SignInPage from './auth/sign-in/+page.svelte';

const authStateMock = vi.hoisted(() => ({
	status: 'idle',
	currentUser: null as CurrentUser | null,
	initialize: vi.fn(),
	navigateToSignIn: vi.fn(),
	handleAuthenticationError: vi.fn(),
	updateCurrentUser: vi.fn(),
	signOutAndRedirect: vi.fn()
}));
const mockPage = vi.hoisted(() => ({
	url: new URL('https://usec.test/vi/account/profile?section=identity#school')
}));

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
// The test runner has no app routes, so an unmocked `match` would trigger a real full-page navigation.
vi.mock('$app/paths', async (importOriginal) => ({
	...(await importOriginal<typeof import('$app/paths')>()),
	match: vi.fn(async () => true)
}));
vi.mock('#lib/auth/navigation.ts', () => ({ assignInternalLocation: vi.fn() }));
vi.mock('$app/state', () => ({
	page: mockPage
}));
vi.mock('#lib/api/auth.ts', () => ({
	startSignIn: vi.fn(),
	updateCurrentUser: vi.fn()
}));
vi.mock('#lib/api/institutions.ts', () => ({ searchInstitutions: vi.fn() }));
vi.mock('#lib/states/auth-state.svelte.ts', () => ({ authState: authStateMock }));

const institution: Institution = {
	id: 7,
	value: '227',
	label: 'University of Science',
	code: 'QST',
	shortName: 'HCMUS',
	eng: 'University of Science',
	type: 'Public',
	location: 'Ho Chi Minh City'
};
const user: CurrentUser = {
	id: 7,
	email: 'player@example.com',
	first_name: 'Minh',
	last_name: 'Nguyen',
	institution
};

beforeEach(() => {
	overwriteGetLocale(() => 'en');
	mockPage.url = new URL('https://usec.test/vi/account/profile?section=identity#school');
	vi.mocked(goto).mockReset().mockResolvedValue(undefined);
	vi.mocked(match).mockReset().mockResolvedValue({ id: '/', params: {} });
	vi.mocked(assignInternalLocation).mockReset();
	vi.mocked(startSignIn).mockReset().mockResolvedValue(undefined);
	vi.mocked(updateCurrentUser).mockReset();
	vi.mocked(searchInstitutions).mockReset().mockResolvedValue([institution]);
	authStateMock.status = 'idle';
	authStateMock.currentUser = null;
	authStateMock.initialize.mockReset();
	authStateMock.navigateToSignIn.mockReset();
	authStateMock.handleAuthenticationError.mockReset().mockReturnValue(false);
	authStateMock.updateCurrentUser.mockReset();
	authStateMock.signOutAndRedirect.mockReset();
});

afterEach(() => {
	overwriteGetLocale(() => 'en');
});

describe('sign-in page', () => {
	const signInButton = () => page.getByRole('button', { name: m.auth_continue_with_usec() });

	it('leaves for Authentik with the localized way back', async () => {
		mockPage.url = new URL('https://usec.test/en/auth/sign-in');
		mockPage.url.searchParams.set('redirect', '/en/account/profile?section=identity#school');
		await render(SignInPage);

		await signInButton().click();

		expect(startSignIn).toHaveBeenCalledExactlyOnceWith(
			'/en/account/profile?section=identity#school'
		);
		await expect
			.element(page.getByRole('button', { name: m.auth_redirecting_to_sign_in() }))
			.toBeDisabled();
	});

	it('refuses a way back to another site', async () => {
		mockPage.url = new URL('https://usec.test/en/auth/sign-in?redirect=//evil.example/');
		await render(SignInPage);

		await signInButton().click();

		expect(startSignIn).toHaveBeenCalledWith('/en/account/registrations');
	});

	it('can be used again after returning with the back button', async () => {
		await render(SignInPage);
		await signInButton().click();

		window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));

		await expect.element(signInButton()).toBeEnabled();
	});

	it.each([
		['cancelled', () => m.auth_error_cancelled()],
		['email_taken', () => m.auth_error_email_taken()],
		['something-new', () => m.auth_sign_in_failed()]
	])('explains and focuses the refusal "%s"', async (code, message) => {
		mockPage.url = new URL(`https://usec.test/en/auth/sign-in?error=${code}`);
		await render(SignInPage);

		await expect.element(page.getByText(message())).toBeVisible();
		await vi.waitFor(() => expect(document.activeElement?.textContent).toContain(message()));
	});

	it('shows an error and stays usable when the server is unreachable', async () => {
		vi.mocked(startSignIn).mockRejectedValue(new TypeError('Offline'));
		await render(SignInPage);

		await signInButton().click();

		await expect.element(page.getByText(m.auth_sign_in_failed())).toBeVisible();
		await expect.element(signInButton()).toBeEnabled();
	});

	it('sends people who are already signed in to where they were going', async () => {
		authStateMock.status = 'signed-in';
		mockPage.url = new URL('https://usec.test/en/auth/sign-in?redirect=/en/tournaments');
		await render(SignInPage);

		await vi.waitFor(() => expect(goto).toHaveBeenCalledWith('/en/tournaments'));
	});

	it('loads a redirect outside the app routes as a full page', async () => {
		vi.mocked(match).mockResolvedValue(null);
		authStateMock.status = 'signed-in';
		mockPage.url = new URL('https://usec.test/en/auth/sign-in?redirect=/admin/');
		await render(SignInPage);

		await vi.waitFor(() => expect(assignInternalLocation).toHaveBeenCalledWith('/admin/'));
		expect(goto).not.toHaveBeenCalled();
	});
});

describe('logout page', () => {
	it('signs out and redirects to the localized home page', async () => {
		authStateMock.signOutAndRedirect.mockClear();
		await render(LogoutPage);

		await vi.waitFor(() => expect(authStateMock.signOutAndRedirect).toHaveBeenCalledWith('/en/'));
		await expect.element(page.getByText(m.auth_signed_out_redirecting())).toBeVisible();
	});
});

describe('profile page', () => {
	it('sends signed-out visitors to sign in', async () => {
		authStateMock.initialize.mockResolvedValue(null);
		authStateMock.status = 'signed-out';
		await render(ProfilePage);

		await vi.waitFor(() => expect(authStateMock.navigateToSignIn).toHaveBeenCalledOnce());
		await expect.element(page.getByText(m.auth_redirecting_to_sign_in())).toBeVisible();
	});

	it('shows email as immutable metadata and saves only editable account identity', async () => {
		authStateMock.initialize.mockResolvedValue(user);
		authStateMock.currentUser = user;
		vi.mocked(updateCurrentUser).mockResolvedValue({
			...user,
			institution: { ...institution, label: 'HCMUS - VNU' }
		});
		const { container } = await render(ProfilePage);
		await vi.waitFor(() => expect(authStateMock.initialize).toHaveBeenCalledOnce());
		authStateMock.updateCurrentUser.mockClear();

		await expect.element(page.getByText(user.email)).toBeInTheDocument();
		expect(container.querySelector('[data-slot="card"]')).not.toBeNull();
		expect(container.querySelector('button[type="submit"]')).toHaveAttribute('data-slot', 'button');
		expect(container.querySelector('input[name="email"]')).toBeNull();
		await page.getByLabelText('First and middle name').fill(' Minh ');
		await page.getByLabelText('Last name').fill(' Nguyen ');
		vi.mocked(searchInstitutions).mockResolvedValue([]);
		await page.getByLabelText('Institution').fill('HCMUS - VNU');
		await page.getByRole('button', { name: 'Use "HCMUS - VNU"' }).click();
		await page.getByRole('button', { name: 'Save profile' }).click();

		await vi.waitFor(() => {
			expect(updateCurrentUser).toHaveBeenCalledWith(user.id, {
				first_name: ' Minh ',
				last_name: ' Nguyen ',
				institution_label: 'HCMUS - VNU'
			});
		});
		expect(authStateMock.updateCurrentUser).toHaveBeenCalledWith({
			...user,
			institution: { ...institution, label: 'HCMUS - VNU' }
		});
		await expect.element(page.getByLabelText('First and middle name')).toHaveValue(user.first_name);
		await expect.element(page.getByLabelText('Last name')).toHaveValue(user.last_name);
		await expect.element(page.getByText('Profile saved.')).toBeInTheDocument();
	});

	it('shows a localized failure when profile hydration is unavailable', async () => {
		authStateMock.initialize.mockResolvedValue(null);
		authStateMock.status = 'unavailable';
		await render(ProfilePage);

		await expect.element(page.getByText(m.profile_load_failed())).toBeVisible();
		expect(authStateMock.handleAuthenticationError).not.toHaveBeenCalled();
	});

	it('delegates unauthorized profile saves to auth state', async () => {
		authStateMock.initialize.mockResolvedValue(user);
		authStateMock.currentUser = user;
		authStateMock.handleAuthenticationError.mockReturnValue(true);
		vi.mocked(updateCurrentUser).mockRejectedValue(new ApiRequestError(401, 'Signed out.'));
		await render(ProfilePage);

		await page.getByRole('button', { name: 'Save profile' }).click();
		await vi.waitFor(() => expect(authStateMock.handleAuthenticationError).toHaveBeenCalledOnce());
	});

	it('renders ordinary profile API field errors without clearing the session', async () => {
		authStateMock.initialize.mockResolvedValue(user);
		authStateMock.currentUser = user;
		vi.mocked(updateCurrentUser).mockRejectedValue(
			new ApiRequestError(400, 'Invalid profile.', {
				institution_label: ['Use 128 characters or fewer.']
			})
		);
		await render(ProfilePage);

		await page.getByRole('button', { name: 'Save profile' }).click();
		await expect.element(page.getByText('Use 128 characters or fewer.')).toBeInTheDocument();
		expect(authStateMock.handleAuthenticationError).toHaveBeenCalledOnce();
	});
});
