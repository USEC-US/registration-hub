import { beforeEach, describe, expect, it, vi } from 'vitest';
import { startSignIn, startSignOut } from './auth';
import { requestJson } from './client';
import { postToServer } from '#lib/auth/navigation.ts';

vi.mock('./client', () => ({
	requestJson: vi.fn(),
	getDefaultApiBaseUrl: () => 'https://usec.test/api'
}));
vi.mock('#lib/auth/navigation.ts', () => ({ postToServer: vi.fn() }));
vi.mock('#lib/auth/session.ts', () => ({ getCsrfToken: () => 'csrf' }));

beforeEach(() => {
	vi.mocked(requestJson).mockReset().mockResolvedValue(undefined);
	vi.mocked(postToServer).mockReset();
	vi.stubGlobal('window', { location: { origin: 'https://usec.test' } });
});

describe('auth api', () => {
	it('gets a CSRF token before leaving for Authentik', async () => {
		await startSignIn('/en/account/profile?a=1');

		expect(requestJson).toHaveBeenCalledWith('/auth/csrf/', { credentials: 'include' });
		expect(postToServer).toHaveBeenCalledWith(
			'https://usec.test/api/auth/oidc/authentik/login/?process=login',
			{ csrfmiddlewaretoken: 'csrf', next: 'https://usec.test/en/account/profile?a=1' }
		);
	});

	it('does not leave when the server is unreachable', async () => {
		vi.mocked(requestJson).mockRejectedValue(new TypeError('Offline'));

		await expect(startSignIn('/')).rejects.toThrow('Offline');
		expect(postToServer).not.toHaveBeenCalled();
	});

	it('signs out on the server and comes back', () => {
		startSignOut('/en');

		expect(postToServer).toHaveBeenCalledWith('https://usec.test/api/auth/session/logout/', {
			csrfmiddlewaretoken: 'csrf',
			next: 'https://usec.test/en'
		});
	});
});
