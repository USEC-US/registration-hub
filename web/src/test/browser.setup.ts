import { vi } from 'vitest';

vi.mock('$app/env/public', () => ({
	PUBLIC_API_BASE_URL: '/api',
	PUBLIC_TURNSTILE_SITE_KEY: undefined
}));
