import { dev } from '$app/env';
import { PUBLIC_TURNSTILE_SITE_KEY } from '$app/env/public';

export type TurnstileAction =
	'sign-in' | 'account-register' | 'registration-submit' | 'payment-proof-submit';

export function getTurnstileSiteKey(): string {
	const siteKey = PUBLIC_TURNSTILE_SITE_KEY?.trim() ?? '';
	if (!siteKey && !dev) {
		throw new Error('PUBLIC_TURNSTILE_SITE_KEY is required outside development.');
	}
	return siteKey;
}

export function hasTurnstileSiteKey(): boolean {
	return getTurnstileSiteKey().length > 0;
}
