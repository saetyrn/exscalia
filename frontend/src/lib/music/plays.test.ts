// Listens made without a connection wait and go later (MUSIC.md 6).
import { describe, expect, it } from 'vitest';
import { ApiError } from '$lib/api';
import { Plays, type Listen } from './plays';

const listen = (song: string, started = 1_800_000_000): Listen => ({
	song,
	device: 'mac',
	seconds: 40,
	duration: 200,
	ended: 'finished',
	repeat: false,
	context: null,
	started
});

function setup() {
	let kept: Listen[] = [];
	const sent: string[] = [];
	let online = true;
	let refuse = new Set<string>();
	const plays = new Plays(
		async (l) => {
			if (!online) throw new ApiError(0, 'Server unreachable');
			if (refuse.has(l.song)) throw new ApiError(404, 'No such song');
			sent.push(l.song);
		},
		() => kept,
		(p) => (kept = p)
	);
	return {
		plays,
		sent,
		kept: () => kept.map((l) => l.song),
		goOffline: () => (online = false),
		goOnline: () => (online = true),
		refuse: (song: string) => (refuse = new Set([song]))
	};
}

describe('Plays', () => {
	it('sends at once when the server answers', async () => {
		const t = setup();
		await t.plays.report(listen('a'));
		expect(t.sent).toEqual(['a']);
		expect(t.kept()).toEqual([]);
	});

	it('keeps listens made offline and sends them, oldest first, once back', async () => {
		const t = setup();
		t.goOffline();
		await t.plays.report(listen('a', 1));
		await t.plays.report(listen('b', 2));
		expect(t.sent).toEqual([]);
		expect(t.kept()).toEqual(['a', 'b']);
		expect(t.plays.waiting).toBe(2);
		t.goOnline();
		await t.plays.report(listen('c', 3));
		await t.plays.flush();
		expect(t.sent).toEqual(['c', 'a', 'b']);
		expect(t.kept()).toEqual([]);
	});

	it('drops a listen the server refuses, so it cannot block the rest', async () => {
		const t = setup();
		t.goOffline();
		await t.plays.report(listen('gone'));
		await t.plays.report(listen('b'));
		t.goOnline();
		t.refuse('gone');
		await t.plays.flush();
		expect(t.sent).toEqual(['b']);
		expect(t.kept()).toEqual([]);
	});

	it('a refused listen sent live is not kept either', async () => {
		const t = setup();
		t.refuse('gone');
		await t.plays.report(listen('gone'));
		expect(t.kept()).toEqual([]);
	});

	it('an empty flush (the page opening) does not stop later ones', async () => {
		const t = setup();
		await t.plays.flush();
		t.goOffline();
		await t.plays.report(listen('a'));
		t.goOnline();
		await t.plays.flush();
		expect(t.sent).toEqual(['a']);
		expect(t.kept()).toEqual([]);
	});

	it('stops when the connection drops again mid-way', async () => {
		const t = setup();
		t.goOffline();
		await t.plays.report(listen('a'));
		await t.plays.report(listen('b'));
		await t.plays.flush();
		expect(t.kept()).toEqual(['a', 'b']);
	});
});
