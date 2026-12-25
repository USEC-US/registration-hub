import { browser } from '$app/env';

const CLEAR_ON_LOGOUT_LOCAL_PREFIXES = [
	'usec-registration-access:v1:',
	'usec-registration-draft:v1:'
];
const CLEAR_ON_LOGOUT_SESSION_PREFIXES = ['usec-payment-intent:'];

function removeStoragePrefixes(storage: Storage | undefined, prefixes: readonly string[]): void {
	if (!storage || typeof storage.length !== 'number' || typeof storage.key !== 'function') return;
	try {
		const keysToRemove: string[] = [];
		for (let index = 0; index < storage.length; index += 1) {
			const key = storage.key(index);
			if (key && prefixes.some((prefix) => key.startsWith(prefix))) {
				keysToRemove.push(key);
			}
		}
		for (const key of keysToRemove) {
			storage.removeItem(key);
		}
	} catch {
		// Ignore unavailable browser storage during cleanup.
	}
}

/**
 * The session cookie itself is hidden from scripts. Django sets this one with every sign-in,
 * so without it nobody is signed in.
 */
export function getCsrfToken(): string | null {
	if (!browser) return null;
	return /(?:^|;\s*)csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? null;
}

export function clearRegistrationBrowserData(): void {
	if (!browser) return;
	removeStoragePrefixes(localStorage, CLEAR_ON_LOGOUT_LOCAL_PREFIXES);
	if (typeof sessionStorage !== 'undefined') {
		removeStoragePrefixes(sessionStorage, CLEAR_ON_LOGOUT_SESSION_PREFIXES);
	}
}
