import type { RegistrationRead } from '#lib/api/types.ts';
import * as m from '#lib/paraglide/messages.js';

export function paymentStatusMessage({
	payment_state,
	expired,
	status,
	team_name,
	tournament_game
}: Pick<RegistrationRead, 'payment_state' | 'expired' | 'status' | 'team_name'> & {
	tournament_game: Pick<RegistrationRead['tournament_game'], 'tournament_name' | 'game_name'>;
}): string {
	if (status === 'REJECTED') return m.registration_rejected_notice();
	if (status === 'WITHDRAWN') return m.registration_withdrawn_notice();
	if (expired || status === 'EXPIRED') return m.registration_expired_notice();
	if (status === 'APPROVED')
		return m.registration_approved_confirmation({
			tournament: tournament_game.tournament_name,
			tournament_game: tournament_game.game_name,
			team: team_name
		});
	switch (payment_state) {
		case 'PENDING':
			return m.payment_pending_review();
		case 'VERIFIED':
			return m.payment_verified_review();
		case 'NOT_REQUIRED':
			return m.payment_free();
		case 'REJECTED':
			return m.payment_proof_rejected();
		case 'UNPAID':
			return m.payment_unpaid();
	}
}

/** Label for the link to the payment page, or null when nothing is left to do there. */
export function paymentLinkLabel({
	payment_required,
	payment_state,
	expired,
	status
}: Pick<RegistrationRead, 'payment_required' | 'payment_state' | 'expired' | 'status'>):
	string | null {
	// Closed entries still need the page: it offers contact details and a new draft.
	if (expired || ['EXPIRED', 'REJECTED', 'WITHDRAWN'].includes(status))
		return m.registration_next_steps();
	return payment_required && ['UNPAID', 'REJECTED'].includes(payment_state)
		? m.payment_page()
		: null;
}
