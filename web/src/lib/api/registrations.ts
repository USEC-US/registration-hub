import { requestJson } from './client';
import type {
	RegistrationPaymentSession,
	RegistrationRead,
	RegistrationSubmissionPayload
} from './types';

export function listRegistrations(userId: number) {
	return requestJson<RegistrationRead[]>('/registrations/', { userId });
}

export function getRegistration(userId: number, id: number) {
	return requestJson<RegistrationRead>(`/registrations/${id}/`, { userId });
}

export function submitRegistration(
	userId: number | null,
	payload: RegistrationSubmissionPayload,
	turnstileToken: string,
	proofFile?: File,
	reference?: string
) {
	const registration = { ...payload, turnstile_token: turnstileToken };
	let body: FormData | typeof registration = registration;
	if (proofFile) {
		body = new FormData();
		body.set('payload', JSON.stringify(registration));
		body.set('proof_file', proofFile);
		if (reference) body.set('reference', reference);
	}
	return requestJson<RegistrationRead>('/registrations/submit/', {
		method: 'POST',
		userId,
		body
	});
}

export function submitSavedRegistration(
	userId: number | null,
	payload: RegistrationSubmissionPayload,
	turnstileToken: string,
	credential: string
) {
	return requestJson<RegistrationRead>('/registrations/submit/', {
		method: 'POST',
		userId,
		headers: { 'X-Registration-Access': credential },
		body: { ...payload, turnstile_token: turnstileToken }
	});
}

export function resumeRegistration(credential: string) {
	return requestJson<RegistrationPaymentSession>('/registrations/resume/', {
		method: 'POST',
		headers: { 'X-Registration-Access': credential },
		body: {}
	});
}

export type RegistrationAccessOptions =
	{ userId: number; credential?: never } | { userId?: never; credential: string };

function privateSessionOptions(options: RegistrationAccessOptions) {
	return {
		userId: options.userId,
		headers: options.credential ? { 'X-Registration-Access': options.credential } : undefined
	};
}

export function getPaymentSession(id: number, options: RegistrationAccessOptions) {
	return requestJson<RegistrationPaymentSession>(`/registrations/${id}/payment-session/`, {
		method: 'POST',
		...privateSessionOptions(options),
		body: {}
	});
}

export function uploadPaymentProof(
	id: number,
	formData: FormData,
	options: RegistrationAccessOptions
) {
	return requestJson<RegistrationPaymentSession>(`/registrations/${id}/payment-proof/`, {
		method: 'POST',
		...privateSessionOptions(options),
		body: formData
	});
}

export function submitPaymentAttempt(
	userId: number,
	registrationId: number,
	formData: FormData,
	turnstileToken: string
) {
	formData.set('turnstile_token', turnstileToken);
	return requestJson<RegistrationRead['payment_attempts'][number]>(
		`/registrations/${registrationId}/payment-attempts/`,
		{ method: 'POST', userId, body: formData }
	);
}

export interface PaymentInstructions {
	token: string;
	transfer_content_template: string;
	transfer_content_limit: number;
	amount: string;
	currency: string;
}
export function reservePaymentInstructions(gameId: number, token?: string) {
	return requestJson<PaymentInstructions>('/payment-references/', {
		method: 'POST',
		body: { tournament_game: gameId, ...(token ? { token } : {}) }
	});
}
export function getPaymentInstructions(userId: number, registrationId: number) {
	return requestJson<{ transfer_content: string; transfer_content_limit: number }>(
		`/registrations/${registrationId}/payment-instructions/`,
		{
			method: 'POST',
			userId
		}
	);
}
