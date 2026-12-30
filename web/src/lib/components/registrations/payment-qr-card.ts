import type { RegistrationPaymentSession } from '#lib/api/types.ts';
import { formatMoney } from '#lib/money.ts';
import * as m from '#lib/paraglide/messages.js';

export async function downloadPaymentCard(
	instructions: NonNullable<RegistrationPaymentSession['instructions']>,
	registrationId: number,
	isActive: () => boolean = () => true
): Promise<void> {
	if (!instructions.qr_png_data_url) return;
	const img = new Image();
	img.src = instructions.qr_png_data_url;
	await img.decode();
	if (!isActive()) return;
	const canvas = document.createElement('canvas');
	canvas.width = 800;
	const ctx = canvas.getContext('2d');
	if (!ctx) return;
	const lines = [
		instructions.bank_name,
		instructions.account_holder,
		instructions.account_number,
		formatMoney(instructions.amount, instructions.currency),
		instructions.qr_contains_transfer_content
			? m.field_transfer_content()
			: m.payment_qr_fallback(),
		instructions.transfer_content
	];
	ctx.font = '24px sans-serif';
	const wrapped: string[] = [];
	for (const line of lines) {
		let part = '';
		for (const char of line) {
			if (ctx.measureText(part + char).width > 736) {
				wrapped.push(part);
				part = '';
			}
			part += char;
		}
		wrapped.push(part);
	}
	canvas.height = 640 + wrapped.length * 34;
	ctx.fillStyle = 'white';
	ctx.fillRect(0, 0, canvas.width, canvas.height);
	ctx.drawImage(img, 120, 24, 560, 560);
	ctx.fillStyle = 'black';
	ctx.font = '24px sans-serif';
	wrapped.forEach((line, index) => ctx.fillText(line, 32, 630 + index * 34));
	const anchor = document.createElement('a');
	anchor.href = canvas.toDataURL('image/png');
	anchor.download = `registration-${registrationId}-payment.png`;
	anchor.click();
}
