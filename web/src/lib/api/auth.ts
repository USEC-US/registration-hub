import { getDefaultApiBaseUrl, requestJson } from './client';
import type { CurrentUser, InstitutionChoice } from './types';
import { postToServer } from '#lib/auth/navigation.ts';
import { getCsrfToken } from '#lib/auth/session.ts';

type AccountIdentityInput = {
	first_name: string;
	last_name: string;
} & InstitutionChoice;

/** Leaves for Authentik. Both take a path on this site to come back to. */
export async function startSignIn(returnTo: string): Promise<void> {
	await requestJson<void>('/auth/csrf/', { credentials: 'include' });
	postToServer(`${getDefaultApiBaseUrl()}/auth/oidc/authentik/login/?process=login`, {
		csrfmiddlewaretoken: getCsrfToken() ?? '',
		next: window.location.origin + returnTo
	});
}

export function startSignOut(returnTo: string): void {
	postToServer(`${getDefaultApiBaseUrl()}/auth/session/logout/`, {
		csrfmiddlewaretoken: getCsrfToken() ?? '',
		next: window.location.origin + returnTo
	});
}

export function getCurrentUser() {
	return requestJson<CurrentUser>('/account/me/', { userId: 'any' });
}

export function updateCurrentUser(userId: number, payload: AccountIdentityInput) {
	return requestJson<CurrentUser>('/account/me/', { method: 'PATCH', userId, body: payload });
}
