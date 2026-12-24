import { beforeEach, describe, expect, it, vi } from 'vitest';
import { clearRegistrationBrowserData, getCsrfToken } from './session';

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

	it.each([
		['', null],
		['theme=dark', null],
		['notcsrftoken=no', null],
		['theme=dark; csrftoken=abc123; other=1', 'abc123']
	])('reads the CSRF token from the cookies "%s"', (cookie, expected) => {
		vi.stubGlobal('document', { cookie });

		expect(getCsrfToken()).toBe(expected);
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
});
