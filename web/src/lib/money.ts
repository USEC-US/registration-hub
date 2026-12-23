import { getLocale } from '#lib/paraglide/runtime.js';

export function formatMoney(amount: string, currency: string): string {
	return new Intl.NumberFormat(getLocale(), { style: 'currency', currency }).format(Number(amount));
}
