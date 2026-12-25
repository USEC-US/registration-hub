import { paraglideVitePlugin } from '@inlang/paraglide-js';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vitest/config';
import { playwright } from '@vitest/browser-playwright';
import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';

export default defineConfig({
	plugins: [
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},

			// adapter-auto only supports some environments, see https://svelte.dev/docs/kit/adapter-auto for a list.
			// If your environment is not supported, or you settled on a specific environment, switch out the adapter.
			// See https://svelte.dev/docs/kit/adapters for more information about adapters.
			adapter: adapter()
		}),

		paraglideVitePlugin({
			project: './project.inlang',
			outdir: './src/lib/paraglide',
			strategy: ['url']
		})
	],
	test: {
		expect: { requireAssertions: true },
		projects: [
			{
				extends: './vite.config.ts',
				test: {
					name: 'client',
					setupFiles: ['./src/test/browser.setup.ts'],
					browser: {
						enabled: true,
						provider: playwright(),
						instances: [{ browser: 'chromium', headless: true }]
					},
					include: ['src/**/*.svelte.{test,spec}.{js,ts}'],
					exclude: ['src/lib/server/**']
				}
			},

			{
				extends: './vite.config.ts',
				test: {
					name: 'server',
					environment: 'node',
					include: ['src/**/*.{test,spec}.{js,ts}'],
					exclude: ['src/**/*.svelte.{test,spec}.{js,ts}']
				}
			}
		],
		coverage: {
			provider: 'v8',
			reporter: ['text', 'json-summary', 'json'],
			reportOnFailure: true,
			include: ['src/**/*.{js,ts,svelte}'],
			exclude: [
				'src/**/*.test.{js,ts}',
				'src/**/*.spec.{js,ts}',
				'src/**/*.e2e.{js,ts}',
				// vendored shadcn-svelte components, regenerated via jsrepo
				'src/lib/components/ui/**',
				// auto-generated Paraglide scripts
				'src/lib/paraglide/**'
			],
			thresholds: {
				lines: 85,
				statements: 85,
				functions: 85,
				branches: 70
			}
		}
	},
	server: {
		proxy: {
			// Sign-in and sign-out need `localhost`, not 127.0.0.1: Django builds the redirect
			// URIs from this host, and Authentik and the session cookie must match them.
			'/media/payment-proofs': {
				target: 'http://127.0.0.1:8000',
				changeOrigin: true
			},
			'/admin': {
				target: 'http://localhost:8000',
				changeOrigin: true,
				secure: false
			},
			'/api/auth/oidc': {
				target: 'http://localhost:8000',
				changeOrigin: true
			},
			'/static': {
				target: 'http://127.0.0.1:8000',
				changeOrigin: true
			}
		}
	}
});
