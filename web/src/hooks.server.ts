import type { Handle } from '@sveltejs/kit/hooks';
import { getTextDirection } from '#lib/paraglide/runtime.js';
import { paraglideMiddleware } from '#lib/paraglide/server.js';

// Django sets its own headers for the API and the admin.
const securityHeaders = {
	// Limiting scripts as well would need nonces and an exception for Turnstile.
	'Content-Security-Policy': "frame-ancestors 'none'; base-uri 'self'; object-src 'none'",
	'X-Content-Type-Options': 'nosniff',
	'Referrer-Policy': 'strict-origin-when-cross-origin'
};

const handleParaglide: Handle = ({ event, resolve }) =>
	// `reroute` delocalizes the URL, so the middleware's rewritten request is not needed.
	paraglideMiddleware(event.request, async ({ locale }) => {
		const response = await resolve(event, {
			transformPageChunk: ({ html }) =>
				html
					.replace('%paraglide.lang%', locale)
					.replace('%paraglide.dir%', getTextDirection(locale))
		});
		for (const [name, value] of Object.entries(securityHeaders)) {
			response.headers.set(name, value);
		}
		return response;
	});

export const handle: Handle = handleParaglide;
