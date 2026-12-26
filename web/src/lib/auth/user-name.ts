import type { CurrentUser } from '#lib/api/types.ts';
import { getLocale } from '#lib/paraglide/runtime.js';

/** The account's full name, in the order the current language uses. */
export function fullName(user: CurrentUser): string {
	return getLocale() === 'vi'
		? `${user.last_name} ${user.first_name}`
		: `${user.first_name} ${user.last_name}`;
}
