import { afterEach, describe, expect, it } from 'vitest';
import { ApiRequestError } from '#lib/api/client.ts';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { formErrorsFrom } from './api-errors';

afterEach(() => overwriteGetLocale(() => 'en'));

function formError(message: string): string {
	overwriteGetLocale(() => 'vi');
	return formErrorsFrom(new ApiRequestError(400, message, {}, [message]), 'dự phòng').formErrors[0];
}

describe('server errors on the Vietnamese site', () => {
	it.each([
		[
			'No active account found with the given credentials',
			'Không thể đăng nhập. Hãy kiểm tra thông tin và thử lại.'
		],
		['Registration capacity has been reached.', 'Nội dung này đã đủ số lượng đăng ký.'],
		['Registration is not open.', 'Hiện không trong thời gian đăng ký.'],
		[
			'Request was throttled. Expected available in 61 seconds.',
			'Bạn đã gửi quá nhiều yêu cầu. Hãy thử lại sau 2 phút.'
		],
		[
			'Player 2: student ID is required for student-only tournaments.',
			'Thành viên 2: Hãy nhập mã số sinh viên.'
		],
		[
			'Upload an image no larger than 10 MB.',
			'Chọn ảnh JPEG, PNG hoặc WebP có dung lượng không quá 10 MB.'
		],
		['Ensure this field has no more than 150 characters.', 'Nhập tối đa 150 ký tự.']
	])('translates "%s"', (message, expected) => {
		expect(formError(message)).toBe(expected);
	});

	it('names the player instead of the raw field path', () => {
		overwriteGetLocale(() => 'vi');
		const cause = new ApiRequestError(400, 'Request failed.', {
			members: ['[1].gamer_tag_snapshot: This field may not be blank.']
		});
		expect(formErrorsFrom(cause, 'dự phòng').fieldErrors.members).toEqual([
			'Thành viên 2: Trường này là bắt buộc.'
		]);
	});

	it('explains a failed security check instead of showing its code', () => {
		overwriteGetLocale(() => 'vi');
		const cause = new ApiRequestError(400, 'Request failed.', {
			turnstile_token: ['timeout-or-duplicate']
		});
		expect(formErrorsFrom(cause, 'dự phòng').fieldErrors.turnstile_token).toEqual([
			'Không thể hoàn tất bước kiểm tra bảo mật. Hãy thử lại.'
		]);
	});

	it('uses the page message when the server gives no reason', () => {
		expect(
			formErrorsFrom(new ApiRequestError(500, 'Request failed.'), 'dự phòng').formErrors
		).toEqual(['dự phòng']);
	});

	it('names the players who share a gamer tag', () => {
		expect(formError('Player 3: gamer tag "Phoenix" is already used by player 1.')).toBe(
			'Thành viên 3: Tên trong game "Phoenix" trùng với thành viên 1.'
		);
	});

	it('translates impossible contact details', () => {
		expect(formError('Enter a phone number with 8 to 15 digits.')).toBe(
			'Nhập số điện thoại có từ 8 đến 15 chữ số.'
		);
		expect(formError('Enter a Facebook link or name.')).toBe('Nhập liên kết hoặc tên Facebook.');
	});

	it('keeps a reason it does not know', () => {
		expect(formError('Something new happened.')).toBe('Something new happened.');
	});
});
