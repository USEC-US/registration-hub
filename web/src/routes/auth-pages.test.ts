import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { render } from 'svelte/server';
import SignInPage from './auth/sign-in/+page.svelte';
import { load } from './auth/register/+page';
import { beforeEach, expect, it, vi } from 'vitest';
import { ssr } from './account/profile/+page';

vi.mock('$app/state', () => ({ page: { url: new URL('http://localhost/en/auth/sign-in') } }));

beforeEach(() => overwriteGetLocale(() => 'en'));

it('keeps the profile page client-only', () => {
	expect(ssr).toBe(false);
});

it('does not enable the sign-in button before its handler is ready', () => {
	const { body } = render(SignInPage);

	expect(body).toMatch(/<button\b(?=[^>]*data-slot="button")[^>]*\bdisabled(?:[\s=>])/);
});

it('sends old sign-up links to the sign-in page, keeping the way back', () => {
	const url = new URL('http://localhost/en/auth/register?redirect=%2Fen%2Ftournaments');

	expect(() => load({ url } as Parameters<typeof load>[0])).toThrow(
		expect.objectContaining({
			status: 307,
			location: '/en/auth/sign-in?redirect=%2Fen%2Ftournaments'
		})
	);
});
