import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
	clearRegistrationBrowserData,
	clearSession,
	getAccessToken,
	getRefreshToken,
	getSessionRevision,
	isSessionAccessToken,
	rotateSession,
	saveSession
} from './session';

vi.mock('$app/env', () => ({ browser: true }));

function makeStorage(map: Map<string, string>) {
	return {
		get length() {
			return map.size;
		},
		key: (index: number) => [...map.keys()][index] ?? null,
		getItem: (key: string) => map.get(key) ?? null,
		setItem: (key: string, value: string) => map.set(key, value),
		removeItem: (key: string) => map.delete(key),
		clear: () => map.clear()
	};
}

describe('session storage', () => {
	const store = new Map<string, string>();
	const sessionStore = new Map<string, string>();

	beforeEach(() => {
		store.clear();
		sessionStore.clear();
		vi.stubGlobal('localStorage', makeStorage(store));
		vi.stubGlobal('sessionStorage', makeStorage(sessionStore));
	});

	it('clearSession clears jwt tokens without wiping guest registration data', () => {
		saveSession({ access: 'access-token', refresh: 'refresh-token' });
		store.set(`usec-registration-access:v1:${'a'.repeat(64)}`, '{"version":1}');
		store.set('usec-registration-draft:v1:10', '{"version":1}');
		sessionStore.set('usec-payment-intent:10', 'intent-token');

		expect(getAccessToken()).toBe('access-token');
		expect(getRefreshToken()).toBe('refresh-token');

		clearSession();

		expect(getAccessToken()).toBeNull();
		expect(getRefreshToken()).toBeNull();
		expect(store.has(`usec-registration-access:v1:${'a'.repeat(64)}`)).toBe(true);
		expect(store.has('usec-registration-draft:v1:10')).toBe(true);
		expect(sessionStore.has('usec-payment-intent:10')).toBe(true);
	});

	it('clearRegistrationBrowserData purges saved registration access, drafts, and payment intents', () => {
		store.set(`usec-registration-access:v1:${'a'.repeat(64)}`, '{"version":1}');
		store.set('usec-registration-draft:v1:10', '{"version":1}');
		store.set('unrelated-key', 'keep');
		sessionStore.set('usec-payment-intent:10', 'intent-token');
		sessionStore.set('other-session', 'keep');

		clearRegistrationBrowserData();

		expect(store.has(`usec-registration-access:v1:${'a'.repeat(64)}`)).toBe(false);
		expect(store.has('usec-registration-draft:v1:10')).toBe(false);
		expect(store.get('unrelated-key')).toBe('keep');
		expect(sessionStore.has('usec-payment-intent:10')).toBe(false);
		expect(sessionStore.get('other-session')).toBe('keep');
	});

	it('caps persisted rotation history length', () => {
		saveSession({ access: 'token-0', refresh: 'refresh-0' });
		const revision = getSessionRevision();
		for (let i = 1; i <= 8; i += 1) {
			expect(
				rotateSession(
					{ access: `token-${i}`, refresh: `refresh-${i}` },
					revision,
					`refresh-${i - 1}`
				)
			).toBe(true);
		}
		expect(isSessionAccessToken('token-8')).toBe(true);
		expect(isSessionAccessToken('token-7')).toBe(true);
		expect(isSessionAccessToken('token-0')).toBe(false);
	});
});
