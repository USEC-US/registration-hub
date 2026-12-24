import { ApiRequestError } from '#lib/api/client.ts';
import * as m from '#lib/paraglide/messages.js';

export interface FormErrorState {
	fieldErrors: Record<string, string[]>;
	formErrors: string[];
}

// The API answers in English. These keys must match the texts in server/ exactly;
// a text that is not listed is shown as it came.
const TRANSLATIONS: Record<string, () => string> = {
	'This field is required.': m.error_field_required,
	'This field may not be blank.': m.error_field_required,
	'This field may not be null.': m.error_field_required,
	'Enter a valid email address.': m.error_email_invalid,
	'user with this email already exists.': m.error_email_taken,
	'This password is too common.': m.error_password_common,
	'This password is entirely numeric.': m.error_password_numeric,
	'No active account found with the given credentials': m.auth_sign_in_failed,
	'Too many failed sign-in attempts. Try again in 15 minutes.': m.error_sign_in_limited,
	'Your session changed. Please try again.': m.error_session_changed,
	'Registration is not open.': m.error_registration_not_open,
	'Tournament is not published.': m.error_registration_not_open,
	'Registration capacity has been reached.': m.stages_full,
	'Receiving-bank settings are disabled.': m.stages_payment_unavailable,
	'Receiving-bank settings are not configured.': m.stages_payment_unavailable,
	'Too many unpaid registrations from this network. Pay for one of them, or try again later.':
		m.error_too_many_unpaid,
	'Enter a phone number with 8 to 15 digits.': m.error_phone,
	'Enter a Facebook link or name.': m.error_facebook,
	'Select an available institution.': m.error_institution_unavailable,
	'Enter 2–5 letters (A–Z) or digits (0–9).': m.team_tag_hint,
	'Date of birth cannot be in the future.': m.error_birth_date,
	'Enter a real date of birth.': m.error_birth_date,
	'Payment reservation has expired.': m.registration_expired_notice,
	'This registration cannot accept another payment proof.': m.error_proof_not_accepted,
	// These follow "Player N: ".
	'this gamer tag already has an active registration in this division.': m.error_duplicate_player,
	'first and last name are required.': m.error_name_required,
	'enter a valid date of birth that is not in the future.': m.error_birth_date,
	'student ID is required for student-only tournaments.': m.error_student_id_required,
	'school is required for student-only tournaments.': m.error_school_required
};

const PATTERNS: [RegExp, (...groups: string[]) => string][] = [
	[/^Player (\d+): (.+)$/, (number, text) => m.error_member({ number, message: translate(text) })],
	[
		/^\[(\d+)\]\.\w+: (.+)$/,
		(index, text) => m.error_member({ number: Number(index) + 1, message: translate(text) })
	],
	[
		/^gamer tag "(.+)" is already used by player (\d+)\.$/,
		(tag, number) => m.error_repeated_tag({ tag, number })
	],
	[/(?:no more than|not exceed) (\d+) characters\.$/, (count) => m.error_max_length({ count })],
	[/at least (\d+) characters\.$/, (count) => m.error_min_length({ count })],
	[/^The password is too similar to the /, () => m.error_password_similar()],
	[
		/^(?:Upload an image|Upload a valid, still|The processed image exceeds)/,
		() => m.payment_image_invalid()
	],
	[/^Date has wrong format\./, () => m.error_birth_date()],
	[/^(?:Exactly|At most) \d+ (?:main players|substitutes) are /, () => m.stages_roster_invalid()],
	[
		/^Request was throttled\.(?: Expected available in (\d+) seconds?\.)?$/,
		(seconds = '60') => m.error_throttled({ minutes: Math.ceil(Number(seconds) / 60) })
	]
];

function translate(message: string): string {
	const known = TRANSLATIONS[message];
	if (known) return known();
	for (const [pattern, text] of PATTERNS) {
		const match = pattern.exec(message);
		if (match) return text(...match.slice(1));
	}
	return message;
}

export function formErrorsFrom(cause: unknown, fallback: string): FormErrorState {
	if (!(cause instanceof ApiRequestError)) {
		return { fieldErrors: {}, formErrors: [fallback] };
	}

	const formErrors = [...cause.nonFieldErrors];
	if (cause.detail && !formErrors.includes(cause.detail)) formErrors.push(cause.detail);
	if (formErrors.length === 0 && Object.keys(cause.fieldErrors).length === 0) {
		// The client uses this text when the server gave no reason.
		formErrors.push(cause.message === 'Request failed.' ? fallback : cause.message || fallback);
	}

	return {
		fieldErrors: Object.fromEntries(
			Object.entries(cause.fieldErrors).map(([field, messages]) => [
				field,
				// Turnstile answers with codes such as "timeout-or-duplicate".
				field === 'turnstile_token' ? [m.turnstile_challenge_error()] : messages.map(translate)
			])
		),
		formErrors: formErrors.map(translate)
	};
}
