import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { sanitizeInternalRedirect } from './navigation';

beforeEach(() => {
	overwriteGetLocale(() => 'vi');
});

afterEach(() => {
	overwriteGetLocale(() => 'vi');
});

describe('sanitizeInternalRedirect', () => {
	it.each([
		'/account/profile?section=identity#school',
		'/vi/account/registrations?status=SUBMITTED#latest'
	])('keeps a localized internal destination: %s', (destination) => {
		expect(sanitizeInternalRedirect(destination)).toBe(destination.slice(1));
	});

	it.each([
		'https://attacker.example/account/profile',
		'//attacker.example/account/profile',
		'javascript:alert(1)',
		'/safe\\attacker.example',
		'/safe%5Cattacker.example',
		'/safe\nnext',
		'/safe%0Anext',
		'/malformed%2',
		'/javascript:alert(1)',
		'/foo:bar'
	])('rejects an unsafe or malformed destination: %s', (destination) => {
		expect(sanitizeInternalRedirect(destination)).toBe('account/registrations');
	});

	it('prefixes the registrations fallback when English is selected', () => {
		overwriteGetLocale(() => 'en');

		expect(sanitizeInternalRedirect(null)).toBe('en/account/registrations');
	});
});
