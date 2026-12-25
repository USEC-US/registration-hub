import { browser } from '$app/env';

export function replaceInternalLocation(href: string): void {
	if (!browser) return;
	window.location.replace(href);
}

export function assignInternalLocation(href: string): void {
	if (!browser) return;
	window.location.assign(href);
}

/** Submits a real form, because the server answers with a redirect to another site. */
export function postToServer(action: string, fields: Record<string, string>): void {
	if (!browser) return;
	const form = document.createElement('form');
	form.method = 'post';
	form.action = action;
	for (const [name, value] of Object.entries(fields)) {
		const input = document.createElement('input');
		input.type = 'hidden';
		input.name = name;
		input.value = value;
		form.append(input);
	}
	document.body.append(form);
	form.submit();
}
