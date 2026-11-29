// The desktop app's disk store (MUSIC.md 6), against an in-memory stand-in for
// the Tauri fs plugin with the same calls the app makes.
import { describe, expect, it } from 'vitest';
import { diskStore, emptyIndex } from './store';

type Fs = typeof import('@tauri-apps/plugin-fs');

function memoryFs() {
	const files = new Map<string, Uint8Array>();
	const dirs = new Set<string>();
	const calls: string[] = [];
	let failWrite: string | null = null;
	const fs = {
		exists: async (p: string) => files.has(p) || dirs.has(p),
		mkdir: async (p: string) => {
			calls.push(`mkdir ${p}`);
			const parts = p.split('/');
			for (let i = 1; i <= parts.length; i++) dirs.add(parts.slice(0, i).join('/'));
		},
		writeFile: async (p: string, data: Uint8Array) => {
			if (failWrite && p.startsWith(failWrite)) throw new Error('No space left on device');
			calls.push(`write ${p}`);
			files.set(p, data);
		},
		rename: async (from: string, to: string) => {
			const data = files.get(from);
			if (!data) throw new Error(`no such file ${from}`);
			files.delete(from);
			files.set(to, data);
		},
		readFile: async (p: string) => {
			const data = files.get(p);
			if (!data) throw new Error(`no such file ${p}`);
			return data;
		},
		readTextFile: async (p: string) => new TextDecoder().decode(files.get(p)),
		remove: async (p: string, opts?: { recursive?: boolean }) => {
			calls.push(`remove ${p}`);
			if (opts?.recursive) {
				for (const key of [...files.keys()]) if (key.startsWith(`${p}/`)) files.delete(key);
				for (const key of [...dirs]) if (key === p || key.startsWith(`${p}/`)) dirs.delete(key);
			} else if (!files.delete(p)) throw new Error(`no such file ${p}`);
		},
		readDir: async (p: string) =>
			[...files.keys()]
				.filter((k) => k.startsWith(`${p}/`) && !k.slice(p.length + 1).includes('/'))
				.map((k) => ({ name: k.slice(p.length + 1), isFile: true, isDirectory: false, isSymlink: false }))
	};
	return {
		fs: fs as unknown as Fs,
		files,
		calls,
		failWrites: (prefix: string | null) => (failWrite = prefix)
	};
}

const song = (bytes: number[], type = 'audio/mpeg') =>
	new Response(new Uint8Array(bytes), { headers: { 'content-type': type } });

describe('diskStore', () => {
	it('keeps a song as a file, reads it back, and lets it go', async () => {
		const mem = memoryFs();
		const store = diskStore(async () => mem.fs);
		expect(await store.put('0123456789abcdef', song([1, 2, 3]))).toBe(3);
		expect(mem.files.has('music/songs/0123456789abcdef')).toBe(true);
		expect(mem.files.has('music/songs/0123456789abcdef.part')).toBe(false);
		const blob = await store.blob('0123456789abcdef', 'audio/flac');
		expect(blob?.type).toBe('audio/flac');
		expect([...new Uint8Array(await blob!.arrayBuffer())]).toEqual([1, 2, 3]);
		await store.remove('0123456789abcdef');
		expect(await store.blob('0123456789abcdef')).toBeNull();
		await store.remove('0123456789abcdef'); // gone already: no error
	});

	it('writes whole files only: a copy cut short is never a song', async () => {
		const mem = memoryFs();
		const store = diskStore(async () => mem.fs);
		await store.put('aaaaaaaaaaaaaaaa', song([1]));
		mem.files.set('music/songs/bbbbbbbbbbbbbbbb.part', new Uint8Array([9])); // a crash mid-write
		expect(await store.list()).toEqual(['aaaaaaaaaaaaaaaa']);
		expect(mem.files.has('music/songs/bbbbbbbbbbbbbbbb.part')).toBe(false);
	});

	it('refuses anything but a song id as a file name', async () => {
		const store = diskStore(async () => memoryFs().fs);
		await expect(store.put('../index.json', song([1]))).rejects.toThrow('Not a song id');
		await expect(store.blob('a/b')).rejects.toThrow('Not a song id');
	});

	it('saves the index and the library listing, one write at a time, the last one winning', async () => {
		const mem = memoryFs();
		const store = diskStore(async () => mem.fs);
		expect(await store.load()).toBeNull();
		const index = emptyIndex();
		const saves = [];
		for (let i = 0; i < 5; i++) {
			index.songs[`s${i}`] = { id: `s${i}`, version: 'v', bytes: 1, area: 'earned', played: 0 };
			saves.push(store.save(structuredClone(index)));
		}
		await Promise.all(saves);
		expect(Object.keys((await store.load())!.songs)).toEqual(['s0', 's1', 's2', 's3', 's4']);
		const listing = { songs: [], folders: [], root: [], revision: 7 } as never;
		await store.keepLibrary(listing);
		expect(await store.library()).toEqual(listing);
	});

	it('a full disk fails the song, not the store', async () => {
		const mem = memoryFs();
		const store = diskStore(async () => mem.fs);
		mem.failWrites('music/songs/');
		await expect(store.put('cccccccccccccccc', song([1, 2]))).rejects.toThrow('No space');
		mem.failWrites(null);
		expect(await store.put('cccccccccccccccc', song([1, 2]))).toBe(2);
	});

	it('clear empties the folder and leaves it ready', async () => {
		const mem = memoryFs();
		const store = diskStore(async () => mem.fs);
		await store.put('dddddddddddddddd', song([1]));
		await store.save(emptyIndex());
		await store.clear();
		expect([...mem.files.keys()]).toEqual([]);
		expect(await store.list()).toEqual([]);
		expect(await store.put('dddddddddddddddd', song([1]))).toBe(1);
	});
});
