import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createRefetcher, realtimeUrl, subscribe, type RealtimeEvent } from './socket.svelte.ts';

const { renewSessionAccessToken } = vi.hoisted(() => ({
	renewSessionAccessToken: vi.fn()
}));
vi.mock('#lib/api/client.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/api/client.ts')>()),
	getDefaultApiBaseUrl: () => 'http://api.test/api',
	renewSessionAccessToken
}));

class FakeSocket {
	static instances: FakeSocket[] = [];
	static OPEN = 1;
	readyState = 0;
	sent: Record<string, unknown>[] = [];
	closed = false;
	onopen: (() => void) | null = null;
	onmessage: ((event: { data: string }) => void) | null = null;
	onclose: (() => void) | null = null;
	constructor(public url: string) {
		FakeSocket.instances.push(this);
	}
	send(frame: string) {
		this.sent.push(JSON.parse(frame));
	}
	close() {
		this.closed = true;
		this.readyState = 3;
	}
	open() {
		this.readyState = FakeSocket.OPEN;
		this.onopen?.();
	}
	receive(message: unknown) {
		this.onmessage?.({ data: typeof message === 'string' ? message : JSON.stringify(message) });
	}
	drop() {
		this.readyState = 3;
		this.onclose?.();
	}
}

const last = () => FakeSocket.instances.at(-1)!;
const collect = () => {
	const events: RealtimeEvent[] = [];
	return { events, onEvent: (event: RealtimeEvent) => events.push(event) };
};
let stops: Array<() => void> = [];
const sub = (...args: Parameters<typeof subscribe>) => {
	const stop = subscribe(...args);
	stops.push(stop);
	return stop;
};

beforeEach(() => {
	vi.useFakeTimers();
	FakeSocket.instances = [];
	renewSessionAccessToken.mockReset();
	vi.stubGlobal('WebSocket', FakeSocket);
});
afterEach(() => {
	stops.forEach((stop) => stop());
	stops = [];
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

describe('realtimeUrl', () => {
	it('swaps the scheme and appends /ws/', () => {
		expect(realtimeUrl('http://127.0.0.1:8015/api')).toBe('ws://127.0.0.1:8015/api/ws/');
		expect(realtimeUrl('https://x.test/api')).toBe('wss://x.test/api/ws/');
	});
});

describe('subscribe', () => {
	it('uses one socket for many subscribers', () => {
		sub('division:1', () => {});
		sub('division:2', () => {});
		expect(FakeSocket.instances).toHaveLength(1);
		last().open();
		expect(last().sent).toEqual([
			{ type: 'subscribe', topic: 'division:1' },
			{ type: 'subscribe', topic: 'division:2' }
		]);
		expect(last().url).toBe('ws://api.test/api/ws/');
	});

	it('sends private credentials, and nothing when there are none', () => {
		sub(
			'registration:4',
			() => {},
			() => ({ credential: 'c' })
		);
		sub(
			'registration:5',
			() => {},
			() => ({ accessToken: 't' })
		);
		const { events, onEvent } = collect();
		sub('registration:6', onEvent, () => null);
		last().open();
		expect(last().sent).toEqual([
			{ type: 'subscribe', topic: 'registration:4', registration_access: 'c' },
			{ type: 'subscribe', topic: 'registration:5', access_token: 't' }
		]);
		expect(events).toEqual([{ type: 'status', live: false }]);
	});

	it('reports live and then resync once subscribed', () => {
		const { events, onEvent } = collect();
		sub('division:1', onEvent);
		last().open();
		last().receive({ type: 'subscribed', topic: 'division:1' });
		expect(events).toEqual([{ type: 'status', live: true }, { type: 'resync' }]);
	});

	it('renews the token and resubscribes when a signed-in topic expires', async () => {
		let token = 'expired-token';
		renewSessionAccessToken.mockImplementation(async () => {
			token = 'fresh-token';
			return token;
		});
		const { events, onEvent } = collect();
		sub('registration:5', onEvent, () => ({ accessToken: token }));
		last().open();
		last().receive({ type: 'subscribed', topic: 'registration:5' });

		last().receive({ type: 'expired', topic: 'registration:5' });
		await vi.advanceTimersByTimeAsync(0);

		expect(renewSessionAccessToken).toHaveBeenCalledWith({ staleAccessToken: 'expired-token' });
		expect(last().sent.at(-1)).toEqual({
			type: 'subscribe',
			topic: 'registration:5',
			access_token: 'fresh-token'
		});
		last().receive({ type: 'subscribed', topic: 'registration:5' });
		expect(events.slice(-3)).toEqual([
			{ type: 'status', live: false },
			{ type: 'status', live: true },
			{ type: 'resync' }
		]);
	});

	it('emits resync and retries renewal after a transient failure on topic expiry', async () => {
		let token = 'expired-token';
		renewSessionAccessToken
			.mockRejectedValueOnce(new TypeError('Offline'))
			.mockImplementationOnce(async () => {
				token = 'fresh-token';
				return token;
			});
		const { events, onEvent } = collect();
		sub('registration:5', onEvent, () => ({ accessToken: token }));
		last().open();
		last().receive({ type: 'subscribed', topic: 'registration:5' });

		last().receive({ type: 'expired', topic: 'registration:5' });
		await vi.advanceTimersByTimeAsync(0);
		expect(events.slice(-2)).toEqual([{ type: 'status', live: false }, { type: 'resync' }]);

		await vi.advanceTimersByTimeAsync(1000);
		expect(renewSessionAccessToken).toHaveBeenCalledTimes(2);
		expect(last().sent.at(-1)).toEqual({
			type: 'subscribe',
			topic: 'registration:5',
			access_token: 'fresh-token'
		});
	});

	it('routes changed by topic and resync to everyone', () => {
		const a = collect();
		const b = collect();
		sub('division:1', a.onEvent);
		sub('division:2', b.onEvent);
		last().open();
		last().receive({ type: 'changed', topic: 'division:1', revision: 7 });
		last().receive({ type: 'resync' });
		expect(a.events).toEqual([
			{ type: 'changed', topic: 'division:1', revision: 7 },
			{ type: 'resync' }
		]);
		expect(b.events).toEqual([{ type: 'resync' }]);
	});

	it('ignores malformed frames', () => {
		const { events, onEvent } = collect();
		sub('division:1', onEvent);
		last().open();
		last().receive('not json');
		last().receive({ type: 'changed' });
		last().receive(null);
		expect(events).toEqual([]);
	});

	it('reports not live when a subscription is denied', () => {
		const { events, onEvent } = collect();
		sub('registration:4', onEvent, () => ({ accessToken: 'expired' }));
		last().open();
		last().receive({ type: 'denied', topic: 'registration:4' });
		expect(events).toEqual([{ type: 'status', live: false }]);
	});

	it('reconnects with backoff, resubscribes and re-reads auth', () => {
		const { events, onEvent } = collect();
		let token = 'one';
		sub('registration:4', onEvent, () => ({ accessToken: token }));
		last().open();
		last().drop();
		expect(events).toEqual([{ type: 'status', live: false }]);

		for (const delay of [1000, 2000, 4000]) {
			const count = FakeSocket.instances.length;
			vi.advanceTimersByTime(delay - 1);
			expect(FakeSocket.instances).toHaveLength(count);
			vi.advanceTimersByTime(1);
			expect(FakeSocket.instances).toHaveLength(count + 1);
			last().drop();
		}
		for (let n = 0; n < 6; n++) {
			vi.advanceTimersByTime(30000);
			last().drop();
		}
		const count = FakeSocket.instances.length;
		vi.advanceTimersByTime(29999);
		expect(FakeSocket.instances).toHaveLength(count);
		vi.advanceTimersByTime(1);
		expect(FakeSocket.instances).toHaveLength(count + 1);

		token = 'two';
		last().open();
		expect(last().sent).toEqual([
			{ type: 'subscribe', topic: 'registration:4', access_token: 'two' }
		]);
		last().receive({ type: 'subscribed', topic: 'registration:4' });
		last().drop();
		vi.advanceTimersByTime(1000); // a successful subscribe resets the backoff
		expect(FakeSocket.instances).toHaveLength(count + 2);
	});

	it('survives a socket that cannot be constructed', () => {
		vi.stubGlobal(
			'WebSocket',
			class {
				constructor() {
					throw new Error('blocked');
				}
			}
		);
		const { events, onEvent } = collect();
		expect(() => sub('division:1', onEvent)).not.toThrow();
		expect(events).toEqual([{ type: 'status', live: false }]);
	});

	it('unsubscribes a topic and closes the socket after the last one', () => {
		const stopA = subscribe('division:1', () => {});
		const stopB = subscribe('division:2', () => {});
		last().open();
		stopA();
		expect(last().sent.at(-1)).toEqual({ type: 'unsubscribe', topic: 'division:1' });
		expect(last().closed).toBe(false);
		stopB();
		expect(last().closed).toBe(true);
		vi.advanceTimersByTime(60000);
		expect(FakeSocket.instances).toHaveLength(1);
	});
});

describe('createRefetcher', () => {
	it('folds bursts into at most two runs', async () => {
		let release!: () => void;
		const run = vi.fn(() => new Promise<void>((resolve) => (release = resolve)));
		const refetch = createRefetcher(run);
		for (let n = 0; n < 5; n++) {
			refetch();
			vi.advanceTimersByTime(20);
		}
		vi.advanceTimersByTime(1500);
		expect(run).toHaveBeenCalledTimes(1);
		refetch();
		refetch();
		release();
		await vi.advanceTimersByTimeAsync(1500);
		expect(run).toHaveBeenCalledTimes(2);
		release();
		await vi.advanceTimersByTimeAsync(3000);
		expect(run).toHaveBeenCalledTimes(2);
	});

	it('swallows errors from run', async () => {
		const run = vi.fn().mockRejectedValue(new Error('boom'));
		createRefetcher(run, 0)();
		await vi.advanceTimersByTimeAsync(10);
		expect(run).toHaveBeenCalledTimes(1);
	});
});
