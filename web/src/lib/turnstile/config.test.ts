import { afterEach, describe, expect, it, vi } from 'vitest';

async function loadConfig(dev: boolean, key: string | undefined) {
	vi.resetModules();
	vi.doMock('$app/env', () => ({ dev, browser: true }));
	vi.doMock('$app/env/public', () => ({ PUBLIC_TURNSTILE_SITE_KEY: key }));
	return import('./config');
}

afterEach(() => {
	vi.doUnmock('$app/env');
	vi.doUnmock('$app/env/public');
});

describe('getTurnstileSiteKey', () => {
	it('returns the trimmed configured key', async () => {
		const { getTurnstileSiteKey, hasTurnstileSiteKey } = await loadConfig(false, '  site-key  ');

		expect(getTurnstileSiteKey()).toBe('site-key');
		expect(hasTurnstileSiteKey()).toBe(true);
	});

	it.each([undefined, '', '   '])('allows a missing key (%s) in development', async (key) => {
		const { getTurnstileSiteKey, hasTurnstileSiteKey } = await loadConfig(true, key);

		expect(getTurnstileSiteKey()).toBe('');
		expect(hasTurnstileSiteKey()).toBe(false);
	});

	it.each([undefined, '', '   '])('requires a key (%s) outside development', async (key) => {
		const { getTurnstileSiteKey } = await loadConfig(false, key);

		expect(() => getTurnstileSiteKey()).toThrow(
			'PUBLIC_TURNSTILE_SITE_KEY is required outside development.'
		);
	});
});
