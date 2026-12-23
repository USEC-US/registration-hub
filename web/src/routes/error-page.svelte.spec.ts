import { beforeEach, expect, it, vi } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import * as m from '#lib/paraglide/messages.js';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import ErrorPage from './+error.svelte';

const pageState = vi.hoisted(() => ({ status: 404 }));
vi.mock('$app/state', () => ({ page: pageState }));

beforeEach(() => overwriteGetLocale(() => 'en'));

it('explains a missing page and links back', async () => {
	pageState.status = 404;
	await render(ErrorPage);
	await expect
		.element(page.getByRole('heading', { name: m.error_not_found_title() }))
		.toBeVisible();
	await expect.element(page.getByText('404')).toBeVisible();
	await expect
		.element(page.getByRole('link', { name: m.action_browse_tournaments() }))
		.toHaveAttribute('href', '/en/tournaments');
	expect(page.getByRole('button', { name: m.error_retry() }).query()).toBeNull();
});

it('offers a retry for other errors', async () => {
	pageState.status = 500;
	await render(ErrorPage);
	await expect
		.element(page.getByRole('heading', { name: m.error_unexpected_title() }))
		.toBeVisible();
	await expect.element(page.getByRole('button', { name: m.error_retry() })).toBeVisible();
});
