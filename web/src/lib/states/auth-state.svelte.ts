import type { CurrentUser } from '#lib/api/types.ts';
import { clearRegistrationBrowserData, getCsrfToken } from '#lib/auth/session.ts';
import { getCurrentUser, startSignOut } from '#lib/api/auth.ts';
import { browser } from '$app/env';
import { localizeInternalHref } from '#lib/navigation.ts';
import { resolve } from '$app/paths';
import { replaceInternalLocation } from '#lib/auth/navigation.ts';
import { ApiRequestError } from '#lib/api/client.ts';

export type AuthStatus = 'idle' | 'loading' | 'signed-in' | 'signed-out' | 'unavailable';

export class AuthState {
	currentUser = $state<CurrentUser | null>(null);
	status = $state<AuthStatus>('idle');
	#initialization: Promise<CurrentUser | null> | null = null;

	/** Asks the server who is signed in. `unavailable` means it could not answer. */
	async initialize(): Promise<CurrentUser | null> {
		if (!browser) return null;
		if (!getCsrfToken()) {
			this.setSignedOut();
			return null;
		}
		this.#initialization ??= this.load().finally(() => {
			this.#initialization = null;
		});
		return this.#initialization;
	}

	updateCurrentUser(user: CurrentUser): void {
		this.currentUser = user;
		this.status = 'signed-in';
	}

	handleAuthenticationError(error: unknown): boolean {
		if (!this.isAuthenticationError(error)) return false;

		this.setSignedOut();
		this.navigateToSignIn();
		return true;
	}

	navigateToSignIn(): void {
		if (!browser) return;

		const currentHref = window.location.pathname + window.location.search + window.location.hash;
		const signInHref = resolve(localizeInternalHref('/auth/sign-in'));
		replaceInternalLocation(signInHref + '?redirect=' + encodeURIComponent(currentHref));
	}

	signOutAndRedirect(targetHref: string = resolve(localizeInternalHref('/'))): void {
		clearRegistrationBrowserData();
		if (getCsrfToken()) startSignOut(targetHref);
		else replaceInternalLocation(targetHref);
	}

	private async load(): Promise<CurrentUser | null> {
		if (!this.currentUser) this.status = 'loading';
		try {
			const user = (await getCurrentUser()) ?? null;
			if (user) this.updateCurrentUser(user);
			else this.setSignedOut();
			return user;
		} catch (error) {
			this.setSignedOut();
			if (!this.isAuthenticationError(error)) this.status = 'unavailable';
			return null;
		}
	}

	private setSignedOut(): void {
		this.currentUser = null;
		this.status = 'signed-out';
	}

	private isAuthenticationError(error: unknown): boolean {
		return error instanceof ApiRequestError && error.status === 401;
	}
}

export const authState = new AuthState();
