import { defineEnvVars } from '@sveltejs/kit/env';

// Both are optional here: dev falls back to defaults, and the consumers
// (api/client.ts, turnstile/config.ts) throw when they're missing in production.
// The schema only rejects values that are present but malformed.
export const variables = defineEnvVars({
	PUBLIC_TURNSTILE_SITE_KEY: {
		public: true,
		schema: (input) => input?.trim() || undefined
	},
	PUBLIC_API_BASE_URL: {
		public: true,
		schema: (input) => {
			const value = input?.trim();
			if (!value) return undefined;
			let protocol: string;
			try {
				protocol = new URL(value).protocol;
			} catch {
				protocol = '';
			}
			if (protocol !== 'http:' && protocol !== 'https:') {
				throw new Error('PUBLIC_API_BASE_URL must be an absolute HTTP(S) URL.');
			}
			return value.replace(/\/+$/, '');
		}
	}
});
