import { render } from 'vitest-browser-svelte';
import { beforeEach, expect, it, vi } from 'vitest';
import { page } from 'vitest/browser';
import * as m from '#lib/paraglide/messages.js';
import TurnstileWidget from './TurnstileWidget.svelte';

const dependencies = vi.hoisted(() => ({
	env: {} as Record<string, string>,
	render: vi.fn()
}));
let appendChildSpy: ReturnType<typeof vi.spyOn> | null = null;
let preventedTurnstileScriptSrcs: string[] = [];

vi.mock('$app/env', () => ({ dev: true, browser: true }));
// Browser-mode mocks snapshot exported values at load, so expose the per-test key through a function.
vi.mock('#lib/turnstile/config.ts', () => ({
	getTurnstileSiteKey: () => dependencies.env.PUBLIC_TURNSTILE_SITE_KEY ?? ''
}));

beforeEach(() => {
	appendChildSpy?.mockRestore();
	preventedTurnstileScriptSrcs = [];
	const appendChild = document.head.appendChild.bind(document.head);
	appendChildSpy = vi.spyOn(document.head, 'appendChild').mockImplementation((node) => {
		if (node instanceof HTMLScriptElement) {
			const src = node.getAttribute('src') ?? '';
			if (src.startsWith('https://challenges.cloudflare.com/turnstile/')) {
				preventedTurnstileScriptSrcs.push(src);
				node.removeAttribute('src');
			}
		}
		return appendChild(node);
	});
	document.body.innerHTML = '';
	document.head.querySelectorAll('script[data-turnstile-api]').forEach((script) => script.remove());
	dependencies.env.PUBLIC_TURNSTILE_SITE_KEY = '';
	dependencies.render.mockReset();
	window.turnstile = undefined;
});

it('renders a development warning when the site key is missing', async () => {
	let token = '';
	await render(TurnstileWidget, {
		action: 'registration-submit',
		get token() {
			return token;
		},
		set token(value) {
			token = value;
		}
	});

	await expect.element(page.getByText(/PUBLIC_TURNSTILE_SITE_KEY/)).toBeVisible();
	expect(token).not.toBe('');
});

it('appends one pending Turnstile script and renders after it loads with a configured key', async () => {
	dependencies.env.PUBLIC_TURNSTILE_SITE_KEY = 'site-key';

	await render(TurnstileWidget, { action: 'registration-submit', token: '' });

	await vi.waitFor(() =>
		expect(document.head.querySelectorAll('script[data-turnstile-api]')).toHaveLength(1)
	);
	const script = document.head.querySelector<HTMLScriptElement>('script[data-turnstile-api]');
	expect(script).not.toBeNull();
	expect(preventedTurnstileScriptSrcs).toEqual([
		'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'
	]);
	expect(dependencies.render).not.toHaveBeenCalled();

	window.turnstile = { render: dependencies.render };
	script!.dispatchEvent(new Event('load'));

	await vi.waitFor(() => expect(dependencies.render).toHaveBeenCalledOnce());
});

it('shows a retryable error when the Turnstile script cannot load', async () => {
	dependencies.env.PUBLIC_TURNSTILE_SITE_KEY = 'site-key';
	let token = 'stale-token';
	await render(TurnstileWidget, {
		action: 'registration-submit',
		get token() {
			return token;
		},
		set token(value) {
			token = value;
		}
	});

	const script = document.head.querySelector<HTMLScriptElement>('script[data-turnstile-api]');
	expect(script).not.toBeNull();
	script!.dispatchEvent(new Event('error'));

	await expect.element(page.getByText(m.turnstile_script_load_error())).toBeVisible();
	expect(token).toBe('');
	await expect.element(page.getByRole('button', { name: m.turnstile_retry() })).toBeVisible();
});

it('renders immediately for a later mount when the Turnstile script is already ready', async () => {
	dependencies.env.PUBLIC_TURNSTILE_SITE_KEY = 'site-key';
	const script = document.createElement('script');
	script.dataset.turnstileApi = 'true';
	document.head.appendChild(script);
	dependencies.render.mockReturnValue('widget-id');
	window.turnstile = { render: dependencies.render, reset: vi.fn() };
	let token = '';

	const widget = await render(TurnstileWidget, {
		action: 'registration-submit',
		get token() {
			return token;
		},
		set token(value) {
			token = value;
		}
	});

	await vi.waitFor(() => expect(dependencies.render).toHaveBeenCalledOnce());
	const options = dependencies.render.mock.calls[0][1];
	expect(options.action).toBe('registration-submit');
	options.callback('verified-token');
	expect(token).toBe('verified-token');
	options['expired-callback']();
	expect(token).toBe('');
	options.callback('replacement-token');
	options['error-callback']();
	expect(token).toBe('');

	widget.component.reset();
	expect(window.turnstile.reset).toHaveBeenCalledWith('widget-id');
});

it('shows retryable errors for Turnstile challenge and unsupported-client callbacks', async () => {
	dependencies.env.PUBLIC_TURNSTILE_SITE_KEY = 'site-key';
	const script = document.createElement('script');
	script.dataset.turnstileApi = 'true';
	document.head.appendChild(script);
	dependencies.render.mockReturnValue('widget-id');
	window.turnstile = { render: dependencies.render, reset: vi.fn() };
	let token = 'verified-token';

	await render(TurnstileWidget, {
		action: 'registration-submit',
		get token() {
			return token;
		},
		set token(value) {
			token = value;
		}
	});

	await vi.waitFor(() => expect(dependencies.render).toHaveBeenCalledOnce());
	const options = dependencies.render.mock.calls[0][1];
	options['error-callback']();
	await expect.element(page.getByText(m.turnstile_challenge_error())).toBeVisible();
	expect(token).toBe('');

	options['unsupported-callback']();
	await expect.element(page.getByText(m.turnstile_unsupported())).toBeVisible();
	await page.getByRole('button', { name: m.turnstile_retry() }).click();
	expect(window.turnstile.reset).toHaveBeenCalledWith('widget-id');
});
