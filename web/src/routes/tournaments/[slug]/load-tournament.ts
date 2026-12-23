import { error } from '@sveltejs/kit';
import { ApiRequestError } from '#lib/api/client.ts';
import { getTournament } from '#lib/api/tournaments.ts';
import * as m from '#lib/paraglide/messages.js';

export async function loadTournament(slug: string, fetcher: typeof fetch) {
	try {
		return await getTournament(slug, { fetcher });
	} catch (cause) {
		// The API answers 400 when the slug holds a NUL byte.
		if (cause instanceof ApiRequestError && [400, 404].includes(cause.status)) {
			error(404, m.tournament_not_found());
		}
		throw cause;
	}
}
