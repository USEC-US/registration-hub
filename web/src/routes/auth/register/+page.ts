import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { localizeInternalHref } from '#lib/navigation.ts';
import type { PageLoad } from './$types';

// Accounts are created in Authentik, from its sign-in page.
export const load: PageLoad = ({ url }) => {
	redirect(307, resolve(localizeInternalHref('/auth/sign-in')) + url.search);
};
