import { expect, test, type Page } from '@playwright/test';

const ADMIN = 'http://127.0.0.1:8015/admin/competitions/competition/';

// Every game is entered through the organizer form: seat i gets in-game place i + 1.
async function recordOpenGames(page: Page, expected: number) {
	for (let done = 0; done < expected; done += 1) {
		await page
			.getByRole('link', { name: /^Record game/ })
			.first()
			.click();
		await expect(page.getByRole('heading', { name: 'Record TFT game' })).toBeVisible();
		const seats = page.locator('select[name^="seat_"]');
		const count = await seats.count();
		expect(count).toBe(8);
		for (let index = 0; index < count; index += 1) {
			await seats.nth(index).selectOption({ index: index + 1 });
		}
		await page.getByRole('button', { name: 'Record TFT game' }).click();
		await expect(page.getByText('Record TFT game completed.')).toBeVisible();
	}
	await expect(page.getByRole('link', { name: /^Record game/ })).toHaveCount(0);
}

test('organizer runs a TFT qualifier, re-seed, handoff, final and correction; spectators read it in EN and VI', async ({
	page
}) => {
	test.setTimeout(300_000);
	page.setDefaultTimeout(15_000);
	await page.goto(ADMIN);
	await page.getByLabel('Email', { exact: false }).fill('journey-organizer@example.test');
	await page.getByLabel('Password', { exact: false }).fill('Journey-test-password-2026');
	await page.getByRole('button', { name: /Log in/ }).click();
	await page.getByRole('link', { name: 'TFT Journey Test · tft-journey' }).click();

	// Stage 1 starts as a private draft: publish the saved random draw.
	await expect(page.getByRole('article', { name: /^Lobby/ })).toHaveCount(2);
	await page.getByRole('link', { name: /Publish saved draw/ }).click();
	await page.getByRole('button', { name: 'Publish bracket' }).click();
	await expect(page.getByRole('link', { name: /^Record game/ })).toHaveCount(2);

	// Rotation 1 (game 1), then re-seed and publish rotation 2 (game 2).
	await recordOpenGames(page, 2);
	await page
		.getByRole('link', { name: /Generate next TFT rotation/ })
		.first()
		.click();
	await page.getByRole('button', { name: 'Generate next TFT rotation' }).click();
	await expect(page.getByText('Private preview')).toBeVisible();
	await page
		.getByRole('link', { name: /Publish saved TFT rotation/ })
		.first()
		.click();
	await page.getByRole('button', { name: 'Publish saved TFT rotation' }).click();
	await expect(page.getByText('Publish saved TFT rotation completed.')).toBeVisible();
	await recordOpenGames(page, 2);

	// Handoff: the top 8 are saved as the final's random draw, then published.
	await page.getByLabel('Stage', { exact: true }).selectOption({ label: '2. Final' });
	await page.getByRole('button', { name: 'View stage' }).click();
	await page
		.getByRole('link', { name: /Generate next stage draw/ })
		.first()
		.click();
	await page.getByRole('button', { name: 'Generate and preview draw' }).click();
	await expect(page.getByRole('article', { name: 'Lobby 1' })).toBeVisible();
	await page.getByRole('link', { name: /Publish saved draw/ }).click();
	await page.getByRole('button', { name: 'Publish bracket' }).click();

	// The final is one lobby of eight with two games; record both.
	await expect(page.getByRole('link', { name: /^Record game/ })).toHaveCount(1);
	await recordOpenGames(page, 2);

	// Correct the final's second game with a private reason.
	await page
		.getByRole('link', { name: /^Correct game/ })
		.last()
		.click();
	const seats = page.locator('select[name^="seat_"]');
	await seats.nth(0).selectOption({ index: 2 });
	await seats.nth(1).selectOption({ index: 1 });
	await page.getByRole('button', { name: 'Preview correction' }).click();
	await expect(page.getByRole('heading', { name: 'Review this correction' })).toBeVisible();
	await page.getByLabel(/reason/i).fill('Browser journey: two placements were entered swapped.');
	await page.getByRole('button', { name: 'Confirm correction' }).click();
	await expect(page.getByText('Correction applied.')).toBeVisible();

	// Spectators: lobbies, standings with the carried column, champion and Changes.
	const tournament = await (
		await page.request.get('http://127.0.0.1:8015/api/tournaments/tft-journey-test/')
	).json();
	const division = tournament.tournament_games.find(
		(game: { game_slug: string }) => game.game_slug === 'tft-journey'
	);
	const competition = await (
		await page.request.get(`http://127.0.0.1:8015/api/tournament-games/${division.id}/competition/`)
	).json();
	const final = competition.stages.find((stage: { name: string }) => stage.name === 'Final');
	const labels = {
		en: {
			stage: 'Stage',
			champion: 'Champion',
			carried: 'Carried',
			lobbies: 'Lobbies',
			standings: 'Standings',
			changes: 'Latest changes',
			corrected: 'Game 2 in lobby 1 corrected',
			published: /Rotation 2 published \(games 2–2\)/
		},
		vi: {
			stage: 'Giai đoạn',
			champion: 'Nhà vô địch',
			carried: 'Mang sang',
			lobbies: 'Phòng',
			standings: 'Bảng xếp hạng',
			changes: 'Cập nhật mới nhất',
			corrected: 'Đã sửa kết quả trận 2 ở phòng 1',
			published: /Đã công bố vòng xoay 2 \(trận 2–2\)/
		}
	} as const;
	for (const locale of ['en', 'vi'] as const) {
		const text = labels[locale];
		await page.goto(
			`/${locale}/tournaments/tft-journey-test/games/${division.id}/bracket?stage=${final.id}`
		);
		await expect(page.getByLabel(text.stage, { exact: true })).toHaveValue(String(final.id));
		await expect(page.getByRole('heading', { name: text.lobbies, exact: true })).toBeVisible();
		await expect(page.getByRole('heading', { name: text.standings, exact: true })).toBeVisible();
		await expect(page.getByRole('columnheader', { name: text.carried, exact: true })).toBeVisible();
		const champion = page.getByRole('region', { name: text.champion });
		await expect(champion).toContainText(/TFT Player \d\d/);
		const leader = await page
			.getByRole('region', { name: text.standings, exact: true })
			.locator('tbody tr')
			.first()
			.getByRole('rowheader')
			.innerText();
		await expect(champion).toContainText(leader);
		await expect(page.getByText(text.corrected)).toBeVisible();
		await expect(page.getByRole('heading', { name: text.changes, exact: true })).toBeVisible();
		await expect(page.getByText('Browser journey: two placements')).toHaveCount(0);

		// The qualifier stage keeps its published rotations and recorded games.
		await page.goto(`/${locale}/tournaments/tft-journey-test/games/${division.id}/bracket`);
		await expect(page.getByText(text.published).first()).toBeVisible();
		await expect(page.getByRole('heading', { name: /Rotation 1|Vòng xoay 1/ })).toBeVisible();
	}
});
