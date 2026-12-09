import {
	expect,
	test,
	type APIRequestContext,
	type Browser,
	type BrowserContext,
	type Page
} from '@playwright/test';

const api = 'http://127.0.0.1:8015';
const password = 'Journey-test-password-2026';
// Mirrors REALTIME_GUEST_CREDENTIAL in server/e2e/fixtures.py (a throwaway database only).
const guestCredential = 'ab'.repeat(32);
const live = (page: Page) => page.locator('[data-slot="badge"][role="status"]');

/** Once live, an idle page must neither reconnect nor keep refetching. */
function watchTraffic(page: Page, apiPath: string) {
	const traffic = { sockets: 0, requests: 0 };
	// Vite's dev server keeps its own HMR socket open, so count only ours.
	page.on('websocket', (socket) => {
		if (socket.url().includes('/api/ws/')) traffic.sockets++;
	});
	page.on('request', (request) => {
		if (request.url().includes(apiPath)) traffic.requests++;
	});
	return async () => {
		await expect(live(page)).toHaveText('Live');
		await page.waitForTimeout(2_500); // the connect-time resync refetch, with its jitter
		const settled = { ...traffic };
		await page.waitForTimeout(4_000);
		expect(traffic).toEqual(settled);
		expect(traffic.sockets).toBe(1);
	};
}

async function divisionId(request: APIRequestContext, gameSlug: string) {
	const response = await request.get(`${api}/api/tournaments/realtime-journey-test/`);
	expect(response.ok()).toBeTruthy();
	const tournament = await response.json();
	return tournament.tournament_games.find(
		(game: { game_slug: string }) => game.game_slug === gameSlug
	).id as number;
}

async function organizerPage(context: BrowserContext) {
	const page = await context.newPage();
	await page.goto(`${api}/admin/`);
	await page.locator('#id_username').fill('journey-organizer@example.test');
	await page.locator('#id_password').fill(password);
	await page.locator('button[type=submit], input[type=submit]').click();
	await expect(page).toHaveURL(`${api}/admin/`);
	return page;
}

async function adminAction(page: Page, id: number, action: string) {
	await page.goto(`${api}/admin/registrations/registration/`);
	await page.locator(`input[name="_selected_action"][value="${id}"]`).check();
	await page.locator('select[name="action"]').first().selectOption(action);
	await page.locator('button[name="index"]').first().click();
	if (action !== 'mark_under_review') await page.getByRole('button', { name: 'Confirm' }).click();
	await expect(
		page.getByText(
			action === 'approve_selected'
				? 'Approved 1 registration(s).'
				: 'Started review for 1 registration(s).',
			{ exact: true }
		)
	).toBeVisible();
}

async function signIn(page: Page, email: string, redirect: string) {
	await page.goto(`/en/auth/sign-in?redirect=${encodeURIComponent(redirect)}`);
	await page.getByLabel('Email', { exact: true }).fill(email);
	await page.getByLabel('Password', { exact: true }).fill(password);
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await expect(page).toHaveURL(redirect);
}

async function submitterRegistrationId(browser: Browser) {
	const context = await browser.newContext();
	try {
		const page = await context.newPage();
		await signIn(page, 'journey-player@example.test', '/en/account/registrations');
		const href = await page
			.locator('a[href*="/account/registrations/"]')
			.filter({ hasText: 'live-submitter' })
			.getAttribute('href');
		return Number(href!.split('/').pop());
	} finally {
		await context.close();
	}
}

async function approve(browser: Browser, registrationId: number) {
	const context = await browser.newContext();
	try {
		const staff = await organizerPage(context);
		await adminAction(staff, registrationId, 'mark_under_review');
		await adminAction(staff, registrationId, 'approve_selected');
	} finally {
		await context.close();
	}
}

test('two bracket tabs update after an admin result', async ({ browser, context, request }) => {
	test.setTimeout(120_000);
	const id = await divisionId(request, 'realtime-live-bracket');
	const bracketPath = `/en/tournaments/realtime-journey-test/games/${id}/bracket`;
	const tabs = [await context.newPage(), await context.newPage()];
	const settle = tabs.map((tab) => watchTraffic(tab, '/competition/'));
	for (const tab of tabs) {
		await tab.goto(bracketPath);
		await expect(tab.getByText('Live Player 1', { exact: true }).first()).toBeVisible();
		await expect(live(tab)).toHaveText('Live');
		await expect(tab.getByText(/has ended/)).toHaveCount(0);
	}
	await Promise.all(settle.map((done) => done()));

	const staffContext = await browser.newContext();
	try {
		const staff = await organizerPage(staffContext);
		await staff.goto(`${api}/admin/competitions/competition/`);
		await staff.getByRole('link', { name: 'Realtime Journey Test · live-bracket' }).click();
		await staff
			.getByRole('article', { name: 'Live Player 1 vs Live Player 2' })
			.getByRole('link', { name: /Enter result/ })
			.click();
		await staff.getByLabel('Live Player 1 — game wins').fill('2');
		await staff.getByLabel('Live Player 2 — game wins').fill('0');
		await staff.getByRole('button', { name: 'Save result', exact: true }).click();
		await expect(
			staff.getByLabel('Match score').getByText('Winner', { exact: true })
		).toBeVisible();
	} finally {
		await staffContext.close();
	}

	for (const tab of tabs) {
		await expect(tab.getByText(/has ended/).first()).toBeVisible({ timeout: 5_000 });
	}
});

test('bracket works with the socket blocked', async ({ page, request }) => {
	await page.routeWebSocket(/\/api\/ws\//, (socket) => socket.close());
	const id = await divisionId(request, 'realtime-live-bracket');
	await page.goto(`/en/tournaments/realtime-journey-test/games/${id}/bracket`);
	await expect(page.getByText('Live Player 1', { exact: true }).first()).toBeVisible();
	await expect(live(page)).toHaveText('Reconnecting…');
	await page.reload();
	await expect(page.getByText('Live Player 1', { exact: true }).first()).toBeVisible();
	await expect(live(page)).toHaveText('Reconnecting…');
});

test('submitter sees approval live', async ({ browser, context }) => {
	test.setTimeout(120_000);
	const id = await submitterRegistrationId(browser);
	const page = await context.newPage();
	const settle = watchTraffic(page, '/api/registrations/');
	await signIn(page, 'journey-player@example.test', `/en/account/registrations/${id}`);
	await settle();
	const timeline = page.getByRole('list', { name: 'Registration status timeline' });
	await expect(timeline).not.toContainText('Approved');

	await approve(browser, id);

	await expect(timeline).toContainText('Approved', { timeout: 5_000 });
});

test('guest sees approval live', async ({ browser, context, request }) => {
	test.setTimeout(120_000);
	const resumed = await request.post(`${api}/api/registrations/resume/`, {
		data: {},
		headers: { 'X-Registration-Access': guestCredential }
	});
	expect(resumed.ok()).toBeTruthy();
	const registrationId = (await resumed.json()).registration.id as number;
	const gameId = await divisionId(request, 'realtime-live-guest');
	const page = await context.newPage();
	await page.goto('/en/auth/sign-in');
	await page.evaluate(
		(entry) =>
			localStorage.setItem(
				`usec-registration-access:v1:${entry.credential}`,
				JSON.stringify(entry)
			),
		{
			version: 1,
			gameId,
			credential: guestCredential,
			attemptState: 'submitted',
			registrationId
		}
	);
	const settle = watchTraffic(page, '/api/registrations/');
	await page.goto(`/en/registrations/${registrationId}/payment`);
	await settle();
	const timeline = page.getByRole('list', { name: 'Registration status timeline' });
	await expect(timeline).not.toContainText('Approved');

	await approve(browser, registrationId);

	await expect(timeline).toContainText('Approved', { timeout: 5_000 });
});

test("another user's socket is denied", async ({ browser, page }) => {
	const id = await submitterRegistrationId(browser);
	await signIn(page, 'journey-organizer@example.test', '/en/account/registrations');
	const reply = await page.evaluate(
		({ url, topic }) =>
			new Promise<{ type: string; topic?: string }>((resolve, reject) => {
				const socket = new WebSocket(url);
				socket.onopen = () =>
					socket.send(
						JSON.stringify({
							type: 'subscribe',
							topic,
							access_token: localStorage.getItem('usec.accessToken')
						})
					);
				socket.onmessage = (event) => {
					const message = JSON.parse(event.data);
					if (message.type === 'resync') return;
					socket.close();
					resolve(message);
				};
				socket.onerror = () => reject(new Error('socket error'));
			}),
		{ url: 'ws://127.0.0.1:8015/api/ws/', topic: `registration:${id}` }
	);
	expect(reply).toEqual({ type: 'denied', topic: `registration:${id}` });
});
