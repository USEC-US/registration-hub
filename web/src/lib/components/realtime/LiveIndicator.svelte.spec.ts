import { expect, it } from 'vitest';
import { render } from 'vitest-browser-svelte';
import * as m from '#lib/paraglide/messages.js';
import LiveIndicator from './LiveIndicator.svelte';

it('says Live when connected', async () => {
	const screen = await render(LiveIndicator, { live: true });
	await expect.element(screen.getByRole('status')).toHaveTextContent(m.realtime_live());
});

it('says Reconnecting… otherwise', async () => {
	const screen = await render(LiveIndicator, { live: false });
	await expect.element(screen.getByRole('status')).toHaveTextContent(m.realtime_reconnecting());
});
