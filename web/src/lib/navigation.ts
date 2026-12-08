import type { Path } from '$app/types';
import { getLocale, locales, localizeHref } from '#lib/paraglide/runtime.js';

type Locale = (typeof locales)[number];
type CurrentUrl = Pick<URL, 'pathname' | 'search' | 'hash'>;

function hasUnsafeRedirectCharacter(value: string): boolean {
	for (const character of value) {
		const codePoint = character.codePointAt(0);
		if (
			codePoint !== undefined &&
			(codePoint === 0x5c || codePoint <= 0x1f || codePoint === 0x7f)
		) {
			return true;
		}
	}
	return false;
}

// SvelteKit 3 `Path`s have no leading `/`; `resolve` parses a `/`-prefixed string as a route ID.
export function toPath(href: string): Path {
	return href.slice(1) as Path;
}

export function localizeInternalHref(href: string): Path {
	return toPath(localizeHref(href, { locale: getLocale() }));
}

export function localizeCurrentHref(currentUrl: CurrentUrl, locale: Locale): Path {
	return toPath(
		localizeHref(`${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`, { locale })
	);
}

export function sanitizeInternalRedirect(destination: string | null | undefined): Path {
	const fallback = () => localizeInternalHref('/account/registrations');
	if (!destination || !destination.startsWith('/') || destination.startsWith('//')) {
		return fallback();
	}
	if (hasUnsafeRedirectCharacter(destination)) return fallback();
	if (/%(?![0-9a-f]{2})/i.test(destination)) return fallback();

	try {
		const decodedDestination = decodeURIComponent(destination);
		if (decodedDestination.startsWith('//') || hasUnsafeRedirectCharacter(decodedDestination)) {
			return fallback();
		}
		if (new URL(destination, 'https://usec.internal').origin !== 'https://usec.internal') {
			return fallback();
		}
	} catch {
		return fallback();
	}

	const path = toPath(destination);
	// Without its `/`, `/foo:bar` reads as a URL scheme, and `resolve` throws on it.
	if (/^[a-z][a-z\d+\-.]*:/i.test(path)) return fallback();
	return path;
}
