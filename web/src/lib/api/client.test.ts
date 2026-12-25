import { describe, expect, expectTypeOf, it, vi } from 'vitest';
import { ApiRequestError, requestJson } from './client';
import type { ApiRequestOptions } from './client';

vi.mock('$app/env', () => ({ dev: false, browser: false }));
vi.mock('#lib/auth/session.ts', () => ({ getCsrfToken: () => 'csrf' }));
vi.mock('$app/env/public', () => ({
	PUBLIC_API_BASE_URL: undefined,
	PUBLIC_TURNSTILE_SITE_KEY: undefined
}));

describe('requestJson', () => {
	it('reads as the expected user and parses json responses', async () => {
		const fetcher = vi.fn().mockResolvedValue(
			new Response(JSON.stringify({ ok: true }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			})
		);

		const result = await requestJson<{ ok: boolean }>('/example/', {
			userId: 7,
			baseUrl: 'http://api.test',
			fetcher
		});

		expect(result.ok).toBe(true);
		const [, init] = fetcher.mock.calls[0];
		expect(fetcher).toHaveBeenCalledWith('http://api.test/example/', expect.any(Object));
		expect(init.credentials).toBe('include');
		expect(init.headers.get('x-session-user')).toBe('7');
		expect(init.headers.has('x-csrftoken')).toBe(false);
	});

	it('sends the CSRF token with changes', async () => {
		const fetcher = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));

		await requestJson('/example/', {
			method: 'PATCH',
			userId: 7,
			baseUrl: 'http://api.test',
			fetcher
		});

		expect(fetcher.mock.calls[0][1].headers.get('x-csrftoken')).toBe('csrf');
	});

	it('never names a user for guests, so the server ignores any session', async () => {
		const fetcher = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));

		await requestJson('/example/', {
			method: 'POST',
			userId: null,
			baseUrl: 'http://api.test',
			fetcher
		});

		expect(fetcher.mock.calls[0][1].headers.has('x-session-user')).toBe(false);
	});

	it('normalizes field errors', async () => {
		const fetcher = vi.fn().mockResolvedValue(
			new Response(JSON.stringify({ email: ['This field is required.'] }), {
				status: 400,
				headers: { 'content-type': 'application/json' }
			})
		);

		await expect(
			requestJson('/example/', { baseUrl: 'http://api.test', fetcher })
		).rejects.toMatchObject({
			status: 400,
			fieldErrors: { email: ['This field is required.'] }
		} satisfies Partial<ApiRequestError>);
	});

	it('normalizes top-level error lists', async () => {
		const fetcher = vi.fn().mockResolvedValue(
			new Response(JSON.stringify(['Registration is closed.', 'Choose another tournament.']), {
				status: 400,
				headers: { 'content-type': 'application/json' }
			})
		);

		await expect(
			requestJson('/example/', { baseUrl: 'http://api.test', fetcher })
		).rejects.toMatchObject({
			status: 400,
			nonFieldErrors: ['Registration is closed.', 'Choose another tournament.']
		} satisfies Partial<ApiRequestError>);
	});

	it('flattens nested field error leaves with their paths', async () => {
		const fetcher = vi.fn().mockResolvedValue(
			new Response(
				JSON.stringify({
					members: [
						{
							gamer_tag_snapshot: ['This field is required.'],
							school_snapshot: ['Ensure this field has no more than 128 characters.']
						},
						{ non_field_errors: ['A captain is required.'] }
					]
				}),
				{ status: 400, headers: { 'content-type': 'application/json' } }
			)
		);

		await expect(
			requestJson('/example/', { baseUrl: 'http://api.test', fetcher })
		).rejects.toMatchObject({
			fieldErrors: {
				members: [
					'[0].gamer_tag_snapshot: This field is required.',
					'[0].school_snapshot: Ensure this field has no more than 128 characters.',
					'[1].non_field_errors: A captain is required.'
				]
			}
		} satisfies Partial<ApiRequestError>);
	});

	it('passes FormData without forcing a content type', async () => {
		const fetcher = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
		const formData = new FormData();
		formData.set('proof_file', new Blob(['proof']), 'proof.txt');

		await requestJson('/example/', {
			method: 'POST',
			baseUrl: 'http://api.test',
			body: formData,
			fetcher
		});

		const [, init] = fetcher.mock.calls[0];
		expect(init?.body).toBe(formData);
		expect((init?.headers as Headers).has('content-type')).toBe(false);
	});

	it('preserves a caller-provided content type for json bodies', async () => {
		const fetcher = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));

		await requestJson('/example/', {
			method: 'POST',
			baseUrl: 'http://api.test',
			body: { ok: true },
			headers: { 'content-type': 'application/merge-patch+json' },
			fetcher
		});

		const [, init] = fetcher.mock.calls[0];
		expect((init?.headers as Headers).get('content-type')).toBe('application/merge-patch+json');
	});

	it('requires an api base url outside development', async () => {
		const fetcher = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));

		await expect(requestJson('/example/', { fetcher })).rejects.toThrow(
			'PUBLIC_API_BASE_URL is required outside development.'
		);

		expect(fetcher).not.toHaveBeenCalled();
	});

	it('rejects a relative configured api base url', async () => {
		vi.resetModules();
		vi.doMock('$app/env/public', () => ({ PUBLIC_API_BASE_URL: '/api' }));
		const { requestJson: requestWithRelativeBase } = await import('./client');
		const fetcher = vi.fn();

		await expect(requestWithRelativeBase('/example/', { fetcher })).rejects.toThrow(
			'PUBLIC_API_BASE_URL must be an absolute HTTP(S) URL.'
		);
		expect(fetcher).not.toHaveBeenCalled();
	});
	it('advertises only supported request body kinds', () => {
		expectTypeOf<ApiRequestOptions>().toMatchTypeOf<{
			body?: FormData | object | null;
		}>();
		expect({ body: new FormData() } satisfies ApiRequestOptions).toBeDefined();
	});
});
