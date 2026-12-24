import { expect, it, vi } from 'vitest';
import { handle } from './hooks.server.ts';

it('sends security headers with every page', async () => {
	const request = new Request('https://usec.test/tournaments');
	const response = await handle({
		event: { request, url: new URL(request.url) } as Parameters<typeof handle>[0]['event'],
		resolve: vi.fn(async () => new Response('<html></html>'))
	});

	expect(response.headers.get('Content-Security-Policy')).toBe(
		"frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
	);
	expect(response.headers.get('X-Content-Type-Options')).toBe('nosniff');
	expect(response.headers.get('Referrer-Policy')).toBe('strict-origin-when-cross-origin');
});
