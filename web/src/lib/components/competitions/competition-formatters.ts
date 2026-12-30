import type {
	CompetitionMatchStatus,
	CompetitionStageStatus,
	EntrantAvailability,
	PublicCompetitionChange,
	PublicCompetitionMatch,
	PublicCompetitionMatchSlot,
	PublicCompetitionMatchSnapshot,
	PublicCompetitionRound,
	PublicCompetitionStage
} from '#lib/api/types.ts';
import * as m from '#lib/paraglide/messages.js';

export const DOUBLE_SECTIONS = ['UPPER', 'LOWER', 'FINALS'] as const;

export type MatchLabel = { code: string; round: string };

export function buildMatchLabels(stages: PublicCompetitionStage[]): Map<number, MatchLabel> {
	const labels = new Map<number, MatchLabel>();
	for (const stage of stages) {
		const isDouble = stage.format === 'DOUBLE_ELIMINATION';
		const rounds = isDouble
			? DOUBLE_SECTIONS.flatMap((section) =>
					stage.rounds.filter((round) => round.section === section)
				)
			: stage.rounds;
		for (const round of rounds) {
			const roundName =
				stage.format === 'SINGLE_ELIMINATION' && round === rounds.at(-1)
					? m.bracket_final_round()
					: roundLabel(round);
			const context =
				isDouble && round.section !== 'FINALS'
					? `${sectionLabel(round.section)} ${roundName}`
					: roundName;
			for (const match of round.matches) {
				labels.set(match.id, {
					// "Vòng chung kết-M9" is too long for a card, and the page names the stage.
					// Change history spans stages, so it keeps the full code.
					code: /-(M\d+)$/.exec(match.code)?.[1] ?? match.code,
					round: stages.length > 1 ? `${stage.name} · ${context}` : context
				});
			}
		}
	}
	return labels;
}

export function availabilityLabel(status: EntrantAvailability): string {
	return status === 'WITHDRAWN'
		? m.bracket_withdrawn()
		: status === 'DISQUALIFIED'
			? m.bracket_disqualified()
			: m.bracket_available();
}

export function lifecycleLabel(state: string): string {
	return state === 'CLOSED'
		? m.bracket_lifecycle_closed()
		: state === 'RETIRED'
			? m.bracket_lifecycle_retired()
			: m.bracket_lifecycle_open();
}

export function stageStatusLabel(status: CompetitionStageStatus): string {
	switch (status) {
		case 'READY':
			return m.bracket_stage_ready();
		case 'IN_PROGRESS':
			return m.bracket_stage_live();
		case 'COMPLETE':
			return m.bracket_stage_complete();
		default:
			return m.bracket_stage_waiting();
	}
}

export function matchStatusLabel(status: CompetitionMatchStatus): string {
	switch (status) {
		case 'LIVE':
			return m.bracket_match_live();
		case 'FINAL':
			return m.bracket_match_final();
		case 'PENDING':
			return m.bracket_match_pending();
		case 'CONDITIONAL':
			return m.bracket_match_conditional();
		case 'NOT_REQUIRED':
			return m.bracket_match_not_required();
	}
}

export function slotLabel(
	slot: PublicCompetitionMatchSlot,
	labels: ReadonlyMap<number, MatchLabel>
): string {
	if (!slot.is_resolved) {
		const code = slot.source_match_id ? labels.get(slot.source_match_id)?.code : null;
		if (code && slot.source_outcome === 'WINNER') return m.bracket_source_winner({ code });
		if (code && slot.source_outcome === 'LOSER') return m.bracket_source_loser({ code });
		return m.bracket_tbd();
	}
	if (slot.is_empty || !slot.entry) return m.bracket_bye();
	return slot.entry.display_tag
		? `${slot.entry.display_name} (${slot.entry.display_tag})`
		: slot.entry.display_name;
}

export function score(match: PublicCompetitionMatch, slot: PublicCompetitionMatchSlot): string {
	if (match.outcome === 'FORFEIT') return isWinner(match, slot) ? 'W' : 'FF';
	const value = slot.position === 1 ? match.side_one_score : match.side_two_score;
	return value === null ? '—' : String(value);
}

export function isWinner(match: PublicCompetitionMatch, slot: PublicCompetitionMatchSlot): boolean {
	return Boolean(match.winner && slot.entry?.id === match.winner.id);
}

export function changeLabel(
	change: PublicCompetitionChange,
	labels: ReadonlyMap<number, MatchLabel>
): string {
	const label = change.match_id === undefined ? undefined : labels.get(change.match_id);
	const code = label ? `${label.code} (${label.round})` : (change.match_code ?? '');
	switch (change.kind) {
		case 'entrant_withdrawn':
		case 'entrant_disqualified':
		case 'entrant_restored':
		case 'entrant_status_changed':
			return m.bracket_availability_change({
				name: change.display_name ?? '',
				status:
					change.after && 'status' in change.after
						? availabilityLabel(change.after.status as EntrantAvailability)
						: ''
			});
		case 'competition_ended':
			return m.bracket_competition_ended();
		case 'competition_reopened':
			return m.bracket_competition_reopened();
		case 'qualification_tie_confirmed':
		case 'group_tie_confirmed':
			return m.bracket_tie_confirmed_change({ group: change.group_name ?? '' });
		case 'tft_game_recorded':
			return m.bracket_tft_game_recorded({
				game: change.game_number ?? '',
				lobby: change.lobby_number ?? ''
			});
		case 'tft_rotation_published':
			return m.bracket_tft_rotation_published({
				number: change.number ?? '',
				first: change.first_game ?? '',
				last: change.last_game ?? ''
			});
		case 'tft_seat_moved':
			return m.bracket_tft_seat_moved({
				from: change.from_lobby ?? '',
				to: change.to_lobby ?? ''
			});
		case 'tft_game_corrected':
			return m.bracket_tft_game_corrected({
				game: change.game_number ?? '',
				lobby: change.lobby_number ?? ''
			});
		case 'swiss_round_published':
			return m.bracket_swiss_round_published({ number: change.round_number ?? '' });
		case 'draw_published':
			return m.bracket_change_draw_published();
		case 'match_scheduled':
			return m.bracket_change_match_scheduled({ code });
		case 'round_series_length_changed':
			return m.bracket_change_round_series();
		case 'match_series_length_changed':
			return m.bracket_change_match_series({ code });
		case 'match_started':
			return m.bracket_change_match_started({ code });
		case 'match_progress_saved':
			return m.bracket_change_score({ code });
		case 'match_finalized':
			return m.bracket_change_match_finalized({ code });
		case 'result_corrected':
			return m.bracket_change_result_corrected({ code });
		default:
			return m.bracket_change_updated();
	}
}

export function sectionLabel(section: string): string {
	switch (section) {
		case 'UPPER':
			return m.bracket_upper();
		case 'LOWER':
			return m.bracket_lower();
		default:
			return m.bracket_finals();
	}
}

export function roundLabel(round: PublicCompetitionRound): string {
	if (round.section === 'FINALS') {
		return round.number === 2 ? m.bracket_reset_final() : m.bracket_final_round();
	}
	return m.bracket_round({ number: round.number });
}

export function snapshotSummary(snapshot: PublicCompetitionMatchSnapshot): string {
	if (snapshot.outcome === 'BYE') {
		return m.bracket_swiss_bye_result({
			name: snapshot.winner ?? snapshot.side_one ?? snapshot.side_two ?? m.bracket_tbd()
		});
	}
	if (!snapshot.winner) {
		return m.bracket_change_result_no_winner({
			outcome:
				snapshot.outcome === 'PLAYED' && snapshot.applied_series_mode === 'FIXED_GAMES'
					? m.bracket_draw()
					: snapshot.outcome
						? outcomeLabel(snapshot.outcome)
						: matchStatusLabel(snapshot.status),
			sideOne: snapshot.side_one ?? m.bracket_tbd(),
			sideOneScore: snapshot.side_one_score ?? '—',
			sideTwoScore: snapshot.side_two_score ?? '—',
			sideTwo: snapshot.side_two ?? m.bracket_tbd()
		});
	}
	return m.bracket_change_result_summary({
		outcome: snapshot.outcome ? outcomeLabel(snapshot.outcome) : matchStatusLabel(snapshot.status),
		sideOne: snapshot.side_one ?? m.bracket_tbd(),
		sideOneScore: snapshot.side_one_score ?? '—',
		sideTwoScore: snapshot.side_two_score ?? '—',
		sideTwo: snapshot.side_two ?? m.bracket_tbd(),
		winner: snapshot.winner
	});
}

export function outcomeLabel(outcome: string): string {
	switch (outcome) {
		case 'PLAYED':
			return m.bracket_outcome_played();
		case 'FORFEIT':
			return m.bracket_outcome_forfeit();
		case 'DOUBLE_FORFEIT':
			return m.bracket_outcome_double_forfeit();
		case 'BYE':
			return m.bracket_outcome_bye();
		case 'EMPTY':
			return m.bracket_outcome_empty();
		default:
			return outcome;
	}
}

export function activationLabel(value: 'ACTIVE' | 'CONDITIONAL' | 'NOT_REQUIRED'): string {
	switch (value) {
		case 'ACTIVE':
			return m.bracket_reset_active();
		case 'CONDITIONAL':
			return m.bracket_match_conditional();
		case 'NOT_REQUIRED':
			return m.bracket_match_not_required();
	}
}

export function qualificationLabel(value: string): string {
	switch (value) {
		case 'PROVISIONAL':
			return m.bracket_provisional();
		case 'TIED':
			return m.bracket_tied();
		case 'QUALIFIED':
			return m.bracket_qualified();
		case 'ACTIVE':
			return m.bracket_swiss_active();
		case 'ELIMINATED':
			return m.bracket_swiss_eliminated();
		case 'NOT_QUALIFIED':
			return m.bracket_not_qualified();
		case 'RESOLVED':
		case 'CONFIRMED':
			return m.bracket_qualification_resolved();
		case 'SUPERSEDED':
			return m.bracket_historical();
		default:
			return m.bracket_awaiting_qualification();
	}
}

export function ruleLabel(rule: string): string {
	switch (rule) {
		case 'OPPONENT_POINTS':
			return m.bracket_opponent_points();
		case 'HEAD_TO_HEAD':
			return m.bracket_head_to_head();
		case 'MATCH_WINS':
			return m.bracket_match_wins();
		case 'GAME_DIFFERENCE':
			return m.bracket_game_difference();
		case 'GAMES_WON':
			return m.bracket_games_won();
		default:
			return rule;
	}
}

export function entryNames(stages: PublicCompetitionStage[], ids: number[]): string {
	return (
		ids
			.map(
				(id) =>
					stages.flatMap((stage) => stage.entries).find((entry) => entry.id === id)?.display_name ??
					''
			)
			.filter(Boolean)
			.join(', ') || m.bracket_awaiting_qualification()
	);
}
