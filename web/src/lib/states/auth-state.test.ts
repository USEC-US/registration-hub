import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiRequestError } from '#lib/api/client.ts';
import type { CurrentUser } from '#lib/api/types.ts';
import { AuthState } from './auth-state.svelte';

const dependencies = vi.hoisted(() => ({
	csrfToken: null as string | null,
	getCurrentUser: vi.fn(),
	startSignOut: vi.fn(),
	clearRegistrationBrowserData: vi.fn(),
	replaceInternalLocation: vi.fn()
}));

vi.mock('$app/env', () => ({ browser: true }));
vi.mock('#lib/api/auth.ts', () => ({
	getCurrentUser: dependencies.getCurrentUser,
	startSignOut: dependencies.startSignOut
}));
vi.mock('#lib/auth/session.ts', () => ({
	getCsrfToken: () => dependencies.csrfToken,
	clearRegistrationBrowserData: dependencies.clearRegistrationBrowserData
}));
vi.mock('#lib/auth/navigation.ts', () => ({
	replaceInternalLocation: dependencies.replaceInternalLocation
}));
vi.mock('#lib/navigation.ts', () => ({
	localizeInternalHref: (href: string) => href.slice(1)
}));
vi.mock('$app/paths', () => ({ resolve: (path: string) => `/${path}` }));

const currentUser: CurrentUser = {
	id: 7,
	email: 'player@example.com',
	first_name: 'Minh',
	last_name: 'Nguyen',
	institution: null
};
const signInUrl = '/auth/sign-in?redirect=%2Faccount%2Fprofile%3Ftab%3Dsecurity%23password';

beforeEach(() => {
	dependencies.csrfToken = 'csrf';
	dependencies.getCurrentUser.mockReset().mockResolvedValue(currentUser);
	dependencies.startSignOut.mockReset();
	dependencies.clearRegistrationBrowserData.mockReset();
	dependencies.replaceInternalLocation.mockReset();
	vi.stubGlobal('window', {
		location: { pathname: '/account/profile', search: '?tab=security', hash: '#password' }
	});
});

describe('AuthState', () => {
	it('is signed out without a request when this browser never signed in', async () => {
		dependencies.csrfToken = null;
		const authState = new AuthState();

		await expect(authState.initialize()).resolves.toBeNull();

		expect(authState.status).toBe('signed-out');
		expect(dependencies.getCurrentUser).not.toHaveBeenCalled();
	});

	it('loads the current user, sharing one request', async () => {
		const authState = new AuthState();

		const loads = [authState.initialize(), authState.initialize()];
		expect(authState.status).toBe('loading');

		await expect(Promise.all(loads)).resolves.toEqual([currentUser, currentUser]);
		expect(authState.status).toBe('signed-in');
		expect(authState.currentUser).toEqual(currentUser);
		expect(dependencies.getCurrentUser).toHaveBeenCalledOnce();
	});

	it('asks again later and notices an ended session', async () => {
		const authState = new AuthState();
		await authState.initialize();
		dependencies.getCurrentUser.mockRejectedValue(new ApiRequestError(401, 'Signed out.'));

		const load = authState.initialize();
		expect(authState.status).toBe('signed-in');

		await expect(load).resolves.toBeNull();
		expect(authState.status).toBe('signed-out');
		expect(authState.currentUser).toBeNull();
	});

	it('is signed out when the server says nobody is signed in', async () => {
		const authState = new AuthState();
		await authState.initialize();
		dependencies.getCurrentUser.mockResolvedValue(undefined);

		await expect(authState.initialize()).resolves.toBeNull();

		expect(authState.status).toBe('signed-out');
		expect(authState.currentUser).toBeNull();
	});

	it('is unavailable, not signed out, when the server cannot answer', async () => {
		dependencies.getCurrentUser.mockRejectedValue(new TypeError('Offline'));
		const authState = new AuthState();

		await expect(authState.initialize()).resolves.toBeNull();

		expect(authState.status).toBe('unavailable');
	});

	it('clears registration data and signs out on the server', () => {
		new AuthState().signOutAndRedirect('/en');

		expect(dependencies.clearRegistrationBrowserData).toHaveBeenCalledOnce();
		expect(dependencies.startSignOut).toHaveBeenCalledWith('/en');
		expect(dependencies.replaceInternalLocation).not.toHaveBeenCalled();
	});

	it('goes straight home when nobody was signed in', () => {
		dependencies.csrfToken = null;

		new AuthState().signOutAndRedirect();

		expect(dependencies.clearRegistrationBrowserData).toHaveBeenCalledOnce();
		expect(dependencies.startSignOut).not.toHaveBeenCalled();
		expect(dependencies.replaceInternalLocation).toHaveBeenCalledWith('/');
	});

	it('sends people whose session ended to sign in, and back afterwards', () => {
		const authState = new AuthState();
		authState.updateCurrentUser(currentUser);

		expect(authState.handleAuthenticationError(new ApiRequestError(401, 'Signed out.'))).toBe(true);

		expect(authState.currentUser).toBeNull();
		expect(dependencies.replaceInternalLocation).toHaveBeenCalledWith(signInUrl);
	});

	it.each([403, 409, 500])('leaves error %i for the caller to show', (status) => {
		expect(new AuthState().handleAuthenticationError(new ApiRequestError(status, 'Error.'))).toBe(
			false
		);
		expect(dependencies.replaceInternalLocation).not.toHaveBeenCalled();
	});
});
