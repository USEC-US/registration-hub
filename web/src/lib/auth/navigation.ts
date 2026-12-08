import { browser } from '$app/env';

export function replaceInternalLocation(href: string): void {
	if (!browser) return;
	window.location.replace(href);
}
