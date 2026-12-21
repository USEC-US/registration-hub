import { ApiRequestError, getDefaultApiBaseUrl, renewSessionAccessToken } from '#lib/api/client.ts';
import type { RegistrationAccessOptions } from '#lib/api/registrations.ts';

export type RealtimeAuth = RegistrationAccessOptions;
export type RealtimeEvent =
	| { type: 'changed'; topic: string; revision?: number }
	| { type: 'resync' }
	| { type: 'status'; live: boolean };

type Subscription = {
	topic: string;
	onEvent: (event: RealtimeEvent) => void;
	auth?: () => RealtimeAuth | null;
	awaitingReply: boolean;
	renewTimer?: ReturnType<typeof setTimeout>;
};

const MIN_BACKOFF_MS = 1000;
const MAX_BACKOFF_MS = 30000;

let socket: WebSocket | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
let failures = 0;
// Plain module state: nothing renders from it, so a reactive set would only add cost.
// eslint-disable-next-line svelte/prefer-svelte-reactivity
const subscriptions = new Set<Subscription>();

export function realtimeUrl(apiBaseUrl: string): string {
	return apiBaseUrl.replace(/\/+$/, '').replace(/^http/, 'ws') + '/ws/';
}

function emit(targets: Iterable<Subscription>, event: RealtimeEvent) {
	for (const subscription of [...targets]) subscription.onEvent(event);
}

function sendSubscribe(subscription: Subscription) {
	const credentials = subscription.auth?.();
	if (credentials === null) {
		subscription.onEvent({ type: 'status', live: false });
		return;
	}
	subscription.awaitingReply = true;
	socket?.send(
		JSON.stringify({
			type: 'subscribe',
			topic: subscription.topic,
			...(credentials?.accessToken && { access_token: credentials.accessToken }),
			...(credentials?.credential && { registration_access: credentials.credential })
		})
	);
}

function clearRenewTimer(subscription: Subscription) {
	if (subscription.renewTimer !== undefined) {
		clearTimeout(subscription.renewTimer);
		subscription.renewTimer = undefined;
	}
}

function renewAndResubscribe(subscription: Subscription, attempt = 0) {
	clearRenewTimer(subscription);
	if (!subscription.auth || !subscriptions.has(subscription)) return;
	const previous = subscription.auth();
	if (!previous?.accessToken) return;
	void renewSessionAccessToken({ staleAccessToken: previous.accessToken })
		.then((fresh) => {
			if (!fresh || !subscriptions.has(subscription)) return;
			if (socket?.readyState === WebSocket.OPEN) sendSubscribe(subscription);
		})
		.catch((error: unknown) => {
			if (!subscriptions.has(subscription)) return;
			emit([subscription], { type: 'resync' });
			if (error instanceof ApiRequestError && error.status === 401) return;
			const delay = Math.min(MIN_BACKOFF_MS * 2 ** attempt, MAX_BACKOFF_MS);
			subscription.renewTimer = setTimeout(() => {
				subscription.renewTimer = undefined;
				if (socket?.readyState === WebSocket.OPEN) renewAndResubscribe(subscription, attempt + 1);
			}, delay);
		});
}

function handleExpired(matching: Subscription[]) {
	emit(matching, { type: 'status', live: false });
	for (const subscription of matching) {
		renewAndResubscribe(subscription);
	}
}

function handleMessage(data: unknown) {
	let message: unknown;
	try {
		message = JSON.parse(String(data));
	} catch {
		return;
	}
	if (typeof message !== 'object' || message === null) return;
	const { type, topic, revision } = message as Record<string, unknown>;
	const matching = [...subscriptions].filter((subscription) => subscription.topic === topic);
	if (type === 'resync') {
		emit(subscriptions, { type: 'resync' });
	} else if (type === 'changed' && typeof topic === 'string') {
		emit(matching, {
			type: 'changed',
			topic,
			...(typeof revision === 'number' && { revision })
		});
	} else if (type === 'expired' && typeof topic === 'string') {
		handleExpired(matching);
	} else if (type === 'subscribed' || type === 'denied') {
		const waiting = matching.filter((subscription) => subscription.awaitingReply);
		for (const subscription of waiting) subscription.awaitingReply = false;
		if (type === 'subscribed') {
			failures = 0;
			emit(waiting, { type: 'status', live: true });
			emit(waiting, { type: 'resync' }); // anything missed before the subscribe landed
		} else {
			emit(waiting, { type: 'status', live: false });
		}
	}
}

function connectionLost() {
	for (const subscription of subscriptions) {
		subscription.awaitingReply = false;
		clearRenewTimer(subscription);
	}
	emit(subscriptions, { type: 'status', live: false });
	if (subscriptions.size === 0) return;
	const delay = Math.min(MIN_BACKOFF_MS * 2 ** failures, MAX_BACKOFF_MS);
	failures += 1;
	reconnectTimer = setTimeout(connect, delay);
}

function connect() {
	reconnectTimer = undefined;
	let current: WebSocket;
	try {
		current = new WebSocket(realtimeUrl(getDefaultApiBaseUrl()));
	} catch {
		// A bad URL or a blocked socket must never break the page; keep retrying quietly.
		connectionLost();
		return;
	}
	socket = current;
	current.onopen = () => subscriptions.forEach(sendSubscribe);
	current.onmessage = (event) => handleMessage(event.data);
	current.onclose = () => {
		if (socket !== current) return;
		socket = null;
		connectionLost();
	};
}

export function subscribe(
	topic: string,
	onEvent: (event: RealtimeEvent) => void,
	auth?: () => RealtimeAuth | null
): () => void {
	const subscription: Subscription = { topic, onEvent, auth, awaitingReply: false };
	subscriptions.add(subscription);
	if (socket === null && reconnectTimer === undefined) connect();
	else if (socket?.readyState === WebSocket.OPEN) sendSubscribe(subscription);

	return () => {
		clearRenewTimer(subscription);
		if (!subscriptions.delete(subscription)) return;
		const topicStillWatched = [...subscriptions].some((other) => other.topic === topic);
		if (subscriptions.size === 0) {
			clearTimeout(reconnectTimer);
			reconnectTimer = undefined;
			failures = 0;
			const closing = socket;
			socket = null;
			closing?.close();
		} else if (!topicStillWatched && socket?.readyState === WebSocket.OPEN) {
			socket.send(JSON.stringify({ type: 'unsubscribe', topic }));
		}
	};
}

/** Folds bursts of nudges into one jittered refetch, with at most one more queued behind it. */
export function createRefetcher(run: () => Promise<void>, maxDelayMs = 1500): () => void {
	let timer: ReturnType<typeof setTimeout> | undefined;
	let running = false;
	let queued = false;

	function schedule() {
		timer = setTimeout(async () => {
			timer = undefined;
			running = true;
			queued = false;
			try {
				await run();
			} catch {
				// The page shows its own load errors.
			} finally {
				running = false;
				if (queued) schedule();
			}
		}, Math.random() * maxDelayMs);
	}

	return () => {
		if (timer !== undefined) return;
		if (running) queued = true;
		else schedule();
	};
}
