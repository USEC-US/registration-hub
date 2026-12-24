import { expect, it } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import type { RegistrationSubmissionPayload } from '#lib/api/types.ts';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import RegistrationReviewStep from './RegistrationReviewStep.svelte';

const member = {
	gamer_tag_snapshot: 'lan#1',
	first_name_snapshot: 'Lan',
	last_name_snapshot: 'Nguyen',
	date_of_birth_snapshot: '2004-02-01',
	student_id_snapshot: '21120001',
	institution_label: 'HCMUS',
	is_captain: true,
	roster_role: 'main' as const,
	display_order: 1
};
const fields: RegistrationSubmissionPayload = {
	tournament_game: 10,
	team_name: 'Blue Team',
	team_tag: 'BLUE',
	submitter_role: 'captain',
	contact_facebook_snapshot: 'fb/lan',
	contact_phone_snapshot: '0901234567',
	members: [
		member,
		{ ...member, gamer_tag_snapshot: 'minh#2', roster_role: 'substitute', display_order: 2 }
	]
};

it('shows each player with a role, a local date and a labelled student ID', async () => {
	overwriteGetLocale(() => 'vi');
	await render(RegistrationReviewStep, {
		fields: { ...fields, members: fields.members },
		institutionLabels: {},
		fee: '50.000 ₫',
		holdMinutes: 60
	});
	const rows = page.getByRole('listitem');
	await expect.element(rows.nth(0)).toMatchTextContent(/Thành viên chính thức/);
	await expect.element(rows.nth(0)).toMatchTextContent(/01\/02\/2004/);
	await expect.element(rows.nth(0)).toMatchTextContent(/Mã số sinh viên: 21120001/);
	await expect.element(rows.nth(0)).not.toMatchTextContent(/bắt buộc/);
	await expect.element(rows.nth(1)).toMatchTextContent(/Thành viên dự bị/);
	await expect.element(page.getByText(/thời hạn thanh toán tối đa 60 phút/)).toBeVisible();
	overwriteGetLocale(() => 'en');
});

it('mentions no payment deadline when the division is free', async () => {
	overwriteGetLocale(() => 'en');
	await render(RegistrationReviewStep, {
		fields,
		institutionLabels: {},
		fee: 'Free',
		holdMinutes: null
	});
	await expect.element(page.getByText('No payment is required.')).toBeVisible();
	await expect.element(page.getByText(/payment hold/)).not.toBeInTheDocument();
});
