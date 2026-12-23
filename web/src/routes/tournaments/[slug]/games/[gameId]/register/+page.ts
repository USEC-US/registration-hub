import { error } from '@sveltejs/kit';
import * as m from '#lib/paraglide/messages.js';
import type { PageLoad } from './$types';
import { loadTournament } from '../../../load-tournament.ts';

export const load: PageLoad = async ({ fetch, params }) => {
	const tournament = await loadTournament(params.slug, fetch);
	const game = tournament.tournament_games.find((item) => item.id === Number(params.gameId));
	if (!game) error(404, m.tournament_game_not_found());
	return { tournament, game };
};
