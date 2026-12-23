<script lang="ts">
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import type { CurrentUser } from '#lib/api/types.ts';
	import { assignInternalLocation } from '#lib/auth/navigation.ts';
	import { localizeCurrentHref, localizeInternalHref } from '#lib/navigation.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale, locales } from '#lib/paraglide/runtime.js';
	import { authState } from '#lib/states/auth-state.svelte.ts';
	import { onMount } from 'svelte';
	import type { Snippet } from 'svelte';
	import { ChevronDown, CircleUserRound } from '@lucide/svelte';
	import Discord from '#lib/components/icons/Discord.svelte';
	import Facebook from '#lib/components/icons/Facebook.svelte';
	import Gmail from '#lib/components/icons/Gmail.svelte';
	import RichText from '#lib/i18n/RichText.svelte';
	import StagingBanner from '#lib/components/layout/StagingBanner.svelte';
	import Button from '#lib/components/ui/button/button.svelte';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.ts';

	interface Props {
		children: Snippet;
	}

	type Locale = (typeof locales)[number];

	let { children }: Props = $props();

	function localeName(locale: Locale): string {
		return locale === 'vi' ? m.locale_name_vi() : m.locale_name_en();
	}

	function changeLocale(locale: Locale): void {
		if (locale === getLocale()) return;

		assignInternalLocation(resolve(localizeCurrentHref(page.url, locale)));
	}

	function welcomeName(user: CurrentUser): string {
		return getLocale() === 'vi'
			? `${user.last_name} ${user.first_name}`
			: `${user.first_name} ${user.last_name}`;
	}

	const accountLinks = $derived(
		authState.currentUser
			? [
					{
						href: '/account/profile',
						label: m.nav_welcome({ name: welcomeName(authState.currentUser) }),
						menuLabel: m.nav_profile()
					},
					{ href: '/account/registrations', label: m.nav_my_registrations() },
					{ href: '/auth/logout', label: m.nav_logout() }
				]
			: []
	);

	onMount(() => {
		void authState.initialize();
	});

	const socials = {
		facebook: {
			href: 'https://facebook.com/hcmusec',
			icon: Facebook
		},
		discord: {
			href: 'https://discord.gg/Ztkk8csTck',
			icon: Discord
		},
		email: {
			href: 'mailto:hcmusec@gmail.com',
			icon: Gmail
		}
	};
</script>

<a
	class="fixed top-4 left-4 z-50 -translate-y-24 border border-accent bg-white px-3 py-2 text-sm font-semibold text-accent focus:translate-y-0"
	href="#main-content"
>
	{m.skip_to_content()}
</a>

<div class="min-h-screen bg-(--board) text-(--text)">
	<StagingBanner />
	<header class="border-(--line)">
		<nav
			class="mx-auto flex max-w-7xl flex-col border-x border-b border-(--line) bg-white md:flex-row"
			aria-label={m.nav_primary_label()}
		>
			<a
				class="flex flex-1 items-center gap-3 px-4 py-4 sm:px-6"
				href={resolve(localizeInternalHref('/'))}
			>
				<picture class="shrink-0">
					<source srcset="/logo/logo.avif" type="image/avif" />
					<source srcset="/logo/logo.webp" type="image/webp" />
					<img
						class="h-12 w-12 object-contain"
						src="/logo/logo.png"
						alt=""
						width="48"
						height="48"
					/>
				</picture>
				<span class="min-w-0">
					<span class="block font-heading text-lg leading-tight font-semibold sm:text-xl">
						{m.app_title()}
					</span>
					<span
						class="mt-1 block text-[0.68rem] font-semibold tracking-[0.14em] text-(--text-muted) uppercase"
					>
						{m.app_kicker()}
					</span>
				</span>
			</a>

			<div class="flex min-h-11 flex-wrap border-(--line)">
				<a
					class="flex min-w-(--nav-cell-min) flex-1 items-center justify-center px-4 py-2 text-center text-lg font-medium"
					style:--nav-cell-min="9rem"
					href={resolve(localizeInternalHref('/tournaments'))}
					aria-current={page.url.pathname.includes('/tournaments') ? 'page' : undefined}
				>
					{m.nav_tournaments()}
				</a>
				<span
					class="flex min-w-(--nav-cell-min) flex-1 cursor-not-allowed items-center justify-center px-4 py-2 text-center text-lg font-medium text-(--text-muted)"
					style:--nav-cell-min="7rem"
					aria-disabled="true"
					title={m.nav_rules_unavailable()}
				>
					{m.nav_rules()}
				</span>
			</div>
		</nav>

		<nav
			class="mx-auto max-w-7xl border-x border-b border-(--line) bg-white"
			aria-label={m.nav_secondary_label()}
		>
			<div class="flex min-h-11 justify-end">
				<div class="flex">
					{#if authState.status === 'signed-in' && authState.currentUser}
						{#each accountLinks as link (link.href)}
							<a
								class="hidden items-center border-(--line) px-4 py-2 text-sm font-medium sm:flex"
								href={resolve(localizeInternalHref(link.href))}
							>
								{link.label}
							</a>
						{/each}
						<div class="flex items-center sm:hidden">
							<DropdownMenu.Root>
								<DropdownMenu.Trigger>
									{#snippet child({ props })}
										<Button {...props} variant="ghost" size="sm">
											<CircleUserRound aria-hidden="true" />
											{m.nav_account()}
											<ChevronDown aria-hidden="true" />
										</Button>
									{/snippet}
								</DropdownMenu.Trigger>
								<DropdownMenu.Content align="end">
									{#each accountLinks as link (link.href)}
										<DropdownMenu.Item class="min-h-11">
											{#snippet child({ props })}
												<a {...props} href={resolve(localizeInternalHref(link.href))}>
													{link.menuLabel ?? link.label}
												</a>
											{/snippet}
										</DropdownMenu.Item>
									{/each}
								</DropdownMenu.Content>
							</DropdownMenu.Root>
						</div>
					{:else if authState.status === 'signed-out'}
						<a
							class="flex items-center border-(--line) px-4 py-2 text-sm font-medium"
							href={resolve(localizeInternalHref('/auth/sign-in'))}
						>
							{m.nav_sign_in()}
						</a>
						<a
							class="flex items-center border-(--line) px-4 py-2 text-sm font-medium"
							href={resolve(localizeInternalHref('/auth/register'))}
						>
							{m.nav_register()}
						</a>
					{:else}
						<span class="block min-h-11 w-44" aria-hidden="true"></span>
					{/if}
				</div>
				<div class="flex items-center px-3">
					<DropdownMenu.Root>
						<DropdownMenu.Trigger>
							{#snippet child({ props })}
								<Button
									{...props}
									variant="ghost"
									size="sm"
									class="border-(--line)"
									aria-label={m.locale_switcher_label()}
								>
									{localeName(getLocale())}
									<ChevronDown />
								</Button>
							{/snippet}
						</DropdownMenu.Trigger>
						<DropdownMenu.Content align="end">
							<DropdownMenu.Group>
								<DropdownMenu.RadioGroup value={getLocale()} aria-label={m.locale_switcher_label()}>
									{#each locales as locale (locale)}
										<DropdownMenu.RadioItem
											value={locale}
											lang={locale}
											onSelect={() => changeLocale(locale)}
										>
											{localeName(locale)}
										</DropdownMenu.RadioItem>
									{/each}
								</DropdownMenu.RadioGroup>
							</DropdownMenu.Group>
						</DropdownMenu.Content>
					</DropdownMenu.Root>
				</div>
			</div>
		</nav>
	</header>

	<main
		class="mx-auto min-h-[calc(100vh-5rem)] max-w-7xl border-x border-(--line) bg-white px-4 py-8 sm:px-6 sm:py-10"
		id="main-content"
	>
		{@render children()}
	</main>

	<footer class=" border-(--line)">
		<div
			id="footer-container"
			class="mx-auto grid max-w-7xl grid-cols-1 flex-row border-x border-t border-(--line) bg-white p-10 lg:grid-cols-2"
		>
			<div id="footer-app-id" class="flex flex-col">
				<picture class="shrink-0">
					<source srcset="/logo/logo.avif" type="image/avif" />
					<source srcset="/logo/logo.webp" type="image/webp" />
					<img
						class="h-16 w-16 object-contain"
						src="/logo/logo.png"
						alt=""
						width="48"
						height="48"
					/>
				</picture>
				<div class="mt-3 ml-3">
					<p class="block font-heading text-lg leading-tight font-semibold sm:text-xl">
						{m.app_title()}
					</p>
					<p
						class="mt-1 block text-[0.68rem] font-semibold tracking-[0.14em] text-(--text-muted) uppercase"
					>
						{m.app_kicker()}
					</p>
				</div>
			</div>
			<div id="contact" class="flex flex-col">
				<div class="mb-6 flex flex-1 flex-wrap gap-3">
					{#each Object.entries(socials) as [key, social] (key)}
						{@const Icon = social.icon}
						<a
							class="flex h-10 w-10 items-center justify-center rounded-full border border-(--line) text-(--text-muted) transition hover:border-accent hover:text-accent"
							href={social.href}
							target="_blank"
							rel="external noopener noreferrer"
							aria-label={key}
						>
							<Icon />
						</a>
					{/each}
				</div>
				<div>
					<RichText message={m.address_title} inputs={{}} />
					<p>
						<RichText message={m.address_1} inputs={{}} />
					</p>
					<p>
						<RichText message={m.address_2} inputs={{}} />
					</p>
				</div>
			</div>
		</div>
	</footer>
</div>
