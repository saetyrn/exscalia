// The sync's ten minutes (MUSIC.md 6): it stops, and says what is left.
import { describe, expect, it } from 'vitest';
import { carryOut, Offline } from './offline.svelte';
import type { Index, SongStore } from './store';
import type { MusicLibrary } from '../types';

const songs = Array.from({ length: 5 }, (_, i) => ({ id: `s${i}`, version: `s${i}.mp3:10`, bytes: 10 }));

describe('carryOut', () => {
	it('stops once the time is up and hands back what is left', async () => {
		let clock = 0;
		const got: string[] = [];
		const out = await carryOut(
			songs,
			async (d) => {
				got.push(d.id);
				clock += 4 * 60_000; // four minutes a song
				return true;
			},
			{ started: 0, limit: 10 * 60_000, now: () => clock }
		);
		expect(got).toEqual(['s0', 's1', 's2']);
		expect(out).toEqual({ left: songs.slice(3), timedOut: true });
	});

	it('stops at a failed download without calling it a timeout', async () => {
		const out = await carryOut(songs, async (d) => d.id !== 's1', { started: 0, limit: 60_000, now: () => 0 });
		expect(out).toEqual({ left: songs.slice(1), timedOut: false });
	});

	it('finishes with nothing left', async () => {
		const steps: number[] = [];
		const out = await carryOut(songs, async () => true, { started: 0, limit: 60_000, now: () => 0, step: (n) => steps.push(n) });
		expect(out).toEqual({ left: [], timedOut: false });
		expect(steps).toEqual([1, 2, 3, 4, 5]);
	});
});

describe('Offline on a store', () => {
	const held = (id: string) => ({ id, version: `${id}:1`, bytes: 1, area: 'earned' as const, played: 0 });
	function fakeStore(index: Index | null, files: string[] | null) {
		const removed: string[] = [];
		let saved: Index | null = null;
		const listing = { songs: [], folders: [], root: [], revision: 3 } as unknown as MusicLibrary;
		const store: SongStore = {
			peek: () => null,
			load: async () => index,
			save: async (i) => void (saved = structuredClone(i)),
			put: async () => 1,
			blob: async () => new Blob([new Uint8Array([1])]),
			remove: async (id) => void removed.push(id),
			clear: async () => {},
			list: async () => files,
			keepLibrary: async () => {},
			library: async () => listing
		};
		return { store, removed, saved: () => saved, listing };
	}

	it('squares the index with the files on disk: lost files are forgotten, strays removed', async () => {
		const index = { songs: { a: held('a'), b: held('b') }, night: '2026-11-27', full: true };
		const t = fakeStore(index, ['a', 'c']);
		const offline = new Offline(t.store, true);
		expect(offline.holds('a')).toBe(false); // not before the disk is read
		await offline.ready;
		expect(offline.holds('a')).toBe(true);
		expect(offline.holds('b')).toBe(false);
		expect(t.removed).toEqual(['c']);
		expect(Object.keys(t.saved()!.songs)).toEqual(['a']);
		expect(t.saved()!.night).toBe('2026-11-27');
		expect(offline.earnedCount).toBe(1);
	});

	it('hands back the kept library only while it holds songs', async () => {
		const t = fakeStore({ songs: { a: held('a') }, night: null, full: false }, ['a']);
		expect(await new Offline(t.store, true).library()).toBe(t.listing);
		const empty = fakeStore(null, []);
		expect(await new Offline(empty.store, true).library()).toBeNull();
	});
});
