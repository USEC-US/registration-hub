import type { PageLoad } from './$types';
import { loadTournament } from './load-tournament.ts';

export const load: PageLoad = async ({ fetch, params }) => ({
	tournament: await loadTournament(params.slug, fetch)
});
