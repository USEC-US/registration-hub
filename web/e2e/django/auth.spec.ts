import { expect, test, type APIRequestContext } from '@playwright/test';

const api = 'http://127.0.0.1:8015';

async function configureOidc(
	request: APIRequestContext,
	options: {
		claims?: {
			sub: string;
			email: string;
			name?: string;
			given_name?: string;
			family_name?: string;
			groups?: string[];
		};
		sid?: string;
		cancel?: boolean;
	}
) {
	const response = await request.post(`${api}/e2e/oidc/`, { data: options });
	expect(response.status()).toBe(204);
}

async function expireSessionViaBackchannel(request: APIRequestContext, sub: string, sid: string) {
	const minted = await request.post(`${api}/e2e/oidc/`, {
		data: { logout_sub: sub, sid }
	});
	expect(minted.ok()).toBeTruthy();
	const { logout_token } = (await minted.json()) as { logout_token: string };
	const response = await request.post(`${api}/api/auth/oidc/authentik/logout/backchannel/`, {
		form: { logout_token }
	});
	expect(response.status()).toBe(200);
}

test('website OIDC sign-in handles cancellation, syncs profile identity, and logs out through Authentik', async ({
	page,
	request
}) => {
	await page.setViewportSize({ width: 1280, height: 800 });

	await configureOidc(request, { cancel: true });
	await page.goto('/en/auth/sign-in?redirect=/en/account/profile');
	await page.getByRole('button', { name: 'Sign in with USEC account', exact: true }).click();

	await expect(page).toHaveURL(
		/\/en\/auth\/sign-in\?error=cancelled&redirect=%2Fen%2Faccount%2Fprofile$/
	);
	await expect(page.getByText('Sign-in was cancelled.', { exact: true })).toBeVisible();

	await configureOidc(request, {
		sid: 'oidc-web-sid-1',
		claims: {
			sub: 'oidc-web-player-1',
			email: 'oidc-web-player@example.test',
			name: 'Nguyễn Văn An',
			given_name: 'Nguyễn Văn An',
			groups: []
		}
	});
	await page.getByRole('button', { name: 'Sign in with USEC account', exact: true }).click();

	await expect(page).toHaveURL(/\/en\/account\/profile$/);
	await expect(page.getByText('Văn An Nguyễn', { exact: true })).toBeVisible();
	await expect(page.getByText('oidc-web-player@example.test', { exact: true })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Welcome, Văn An Nguyễn' })).toBeVisible();

	await page.evaluate(() => {
		localStorage.setItem('usec-registration-draft:v1:999', '{"step":"details"}');
	});
	const endSession = page.waitForRequest(
		(r) => r.url().includes('/end-session/') && r.url().includes('id_token_hint=')
	);
	await page.getByRole('link', { name: 'Log out', exact: true }).click();
	await endSession;

	await expect(page).toHaveURL(/\/en\/?$/);
	await expect(page.getByRole('link', { name: 'Sign in', exact: true })).toBeVisible();
	const remainingDraft = await page.evaluate(() =>
		localStorage.getItem('usec-registration-draft:v1:999')
	);
	expect(remainingDraft).toBeNull();

	await page.goto('/en/account/registrations');
	await expect(page).toHaveURL(/\/en\/auth\/sign-in\?redirect=%2Fen%2Faccount%2Fregistrations$/);
});

test('expired OIDC session redirects active profile tab to sign-in and returns after re-login', async ({
	page,
	request
}) => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await configureOidc(request, {
		sid: 'oidc-expire-sid-1',
		claims: {
			sub: 'oidc-expire-player',
			email: 'oidc-expire@example.test',
			name: 'Lê Minh',
			given_name: 'Lê Minh',
			groups: []
		}
	});

	await page.goto('/en/auth/sign-in?redirect=/en/account/profile');
	await page.getByRole('button', { name: 'Sign in with USEC account', exact: true }).click();
	await expect(page).toHaveURL(/\/en\/account\/profile$/);
	await expect(page.getByText('Minh Lê', { exact: true })).toBeVisible();

	await expireSessionViaBackchannel(request, 'oidc-expire-player', 'oidc-expire-sid-1');

	await page.getByRole('button', { name: 'Save profile', exact: true }).click();
	await expect(page).toHaveURL(/\/en\/auth\/sign-in\?redirect=%2Fen%2Faccount%2Fprofile$/);

	await configureOidc(request, {
		sid: 'oidc-expire-sid-2',
		claims: {
			sub: 'oidc-expire-player',
			email: 'oidc-expire@example.test',
			name: 'Phạm Quốc Bảo',
			given_name: 'Phạm Quốc Bảo',
			groups: []
		}
	});
	await page.getByRole('button', { name: 'Sign in with USEC account', exact: true }).click();
	await expect(page).toHaveURL(/\/en\/account\/profile$/);
	await expect(page.getByText('Quốc Bảo Phạm', { exact: true })).toBeVisible();
});

test('admin OIDC sign-in grants and revokes organizer access from USEC Organizers group', async ({
	page,
	request
}) => {
	await page.setViewportSize({ width: 1440, height: 1000 });
	await configureOidc(request, {
		sid: 'oidc-admin-sid-1',
		claims: {
			sub: 'oidc-organizer-subject',
			email: 'oidc-organizer@example.test',
			name: 'Trần Thị Bình',
			given_name: 'Trần Thị Bình',
			groups: ['USEC Organizers']
		}
	});

	await page.goto(`${api}/admin/login/?next=/admin/tournaments/tournament/`);
	await page.getByRole('button', { name: 'Sign in with USEC account', exact: true }).click();
	await expect(page).toHaveURL(`${api}/admin/tournaments/tournament/`);
	await expect(page.getByText('Registration Journey Test')).toBeVisible();

	await page.locator('.group\\/navigation-user').click();
	await page.locator('#logout-form button[type="submit"]').click();
	await expect(page).toHaveURL(`${api}/admin/login/`);

	await configureOidc(request, {
		sid: 'oidc-admin-sid-2',
		claims: {
			sub: 'oidc-organizer-subject',
			email: 'oidc-organizer@example.test',
			name: 'Trần Thị Bình',
			given_name: 'Trần Thị Bình',
			groups: []
		}
	});
	await page.getByRole('button', { name: 'Sign in with USEC account', exact: true }).click();
	await expect(page).toHaveURL(/\/admin\/login\/\?next=\/admin\/$/);
	await expect(page.locator('#id_username')).toBeVisible();
});
