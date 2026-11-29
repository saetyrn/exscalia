// Where the offline songs live (MUSIC.md 6). The web and the phone keep them
// in the browser's Cache Storage with the index in localStorage; the desktop
// app keeps them as files in its own data folder (Tauri fs plugin, limited to
// music/ by desktop/src-tauri/capabilities/default.json), the index beside
// them. offline.svelte.ts decides what to keep; this only stores.
import type { Held } from './plan';
import type { MusicLibrary } from '../types';

export type Index = { songs: Record<string, Held>; night: string | null; full: boolean };

export const emptyIndex = (): Index => ({ songs: {}, night: null, full: false });

export interface SongStore {
	/** The index, readable at once where the store allows (the web). */
	peek(): Index | null;
	load(): Promise<Index | null>;
	save(index: Index): Promise<void>;
	/** Keep a downloaded song. Answers the bytes kept. */
	put(id: string, res: Response): Promise<number>;
	blob(id: string, type?: string): Promise<Blob | null>;
	remove(id: string): Promise<void>;
	clear(): Promise<void>;
	/** Songs with a stored copy, or null where listing is not worth it. */
	list(): Promise<string[] | null>;
	/** The last library listing, for opening without a connection. */
	keepLibrary(data: MusicLibrary): Promise<void>;
	library(): Promise<MusicLibrary | null>;
}

// -- the browser -----------------------------------------------------------------

const CACHE = 'exscalia-music-v1';
const INDEX_KEY = 'exscalia.music.offline';
const songKey = (id: string) => new Request(`/__music-offline/${encodeURIComponent(id)}`);
const libraryKey = () => new Request('/__music-offline/library');

export function readJson<T extends object>(key: string, fallback: T): T {
	try {
		const raw = localStorage.getItem(key);
		return raw ? { ...fallback, ...JSON.parse(raw) } : fallback;
	} catch {
		return fallback;
	}
}

export function writeJson(key: string, value: unknown) {
	try {
		localStorage.setItem(key, JSON.stringify(value));
	} catch {
		/* full or private: the cache still works for this visit */
	}
}

export const browserStore: SongStore = {
	peek: () => readJson(INDEX_KEY, emptyIndex()),
	load: async () => readJson(INDEX_KEY, emptyIndex()),
	save: async (index) => writeJson(INDEX_KEY, index),
	async put(id, res) {
		const bytes = Number(res.headers.get('content-length') ?? 0);
		await (await caches.open(CACHE)).put(songKey(id), res);
		return bytes;
	},
	async blob(id) {
		const hit = await (await caches.open(CACHE)).match(songKey(id));
		return hit ? hit.blob() : null;
	},
	async remove(id) {
		await (await caches.open(CACHE)).delete(songKey(id));
	},
	async clear() {
		await caches.delete(CACHE);
		writeJson(INDEX_KEY, emptyIndex());
	},
	list: async () => null,
	async keepLibrary(data) {
		await (await caches.open(CACHE)).put(libraryKey(), new Response(JSON.stringify(data)));
	},
	async library() {
		const hit = await (await caches.open(CACHE)).match(libraryKey());
		return hit ? hit.json() : null;
	}
};

// -- the desktop app's disk --------------------------------------------------------

type Fs = typeof import('@tauri-apps/plugin-fs');

const DIR = 'music';
const SONGS = `${DIR}/songs`;
/** Song ids are sixteen hex digits (backend/app/music.py); anything else is
 * not stored rather than turned into a path. */
const SAFE = /^[A-Za-z0-9_-]{1,64}$/;

function fileFor(id: string): string {
	if (!SAFE.test(id)) throw new Error('Not a song id');
	return `${SONGS}/${id}`;
}

export function diskStore(load: () => Promise<Fs> = () => import('@tauri-apps/plugin-fs')): SongStore {
	let ready: Promise<{ fs: Fs; base: { baseDir: number } }> | null = null;
	const open = () =>
		(ready ??= (async () => {
			const fs = await load();
			const base = { baseDir: (await import('@tauri-apps/api/path')).BaseDirectory.AppLocalData };
			if (!(await fs.exists(SONGS, base))) await fs.mkdir(SONGS, { ...base, recursive: true });
			return { fs, base };
		})());
	const readText = async (path: string) => {
		const { fs, base } = await open();
		try {
			return (await fs.exists(path, base)) ? await fs.readTextFile(path, base) : null;
		} catch {
			return null;
		}
	};
	// Written whole, then renamed into place: a copy cut short by a crash or
	// a full disk is never taken for a song.
	const writeWhole = async (path: string, data: Uint8Array) => {
		const { fs, base } = await open();
		await fs.writeFile(`${path}.part`, data, base);
		await fs.rename(`${path}.part`, path, { oldPathBaseDir: base.baseDir, newPathBaseDir: base.baseDir });
	};
	// One write at a time: the index is saved on every change, and two writes
	// racing through the same .part file would lose one.
	let writing: Promise<void> = Promise.resolve();
	const queued = (path: string, text: string) =>
		(writing = writing.then(() => writeWhole(path, new TextEncoder().encode(text))).catch(() => {}));
	return {
		peek: () => null,
		async load() {
			const raw = await readText(`${DIR}/index.json`);
			if (!raw) return null;
			try {
				return { ...emptyIndex(), ...JSON.parse(raw) };
			} catch {
				return null;
			}
		},
		save: (index) => queued(`${DIR}/index.json`, JSON.stringify(index)),
		async put(id, res) {
			const data = new Uint8Array(await res.arrayBuffer());
			await writeWhole(fileFor(id), data);
			return data.byteLength;
		},
		async blob(id, type) {
			const { fs, base } = await open();
			const path = fileFor(id);
			if (!(await fs.exists(path, base))) return null;
			const data = await fs.readFile(path, base);
			return new Blob([data], type ? { type } : {});
		},
		async remove(id) {
			const { fs, base } = await open();
			const path = fileFor(id);
			if (await fs.exists(path, base)) await fs.remove(path, base);
		},
		async clear() {
			const { fs, base } = await open();
			if (await fs.exists(DIR, base)) await fs.remove(DIR, { ...base, recursive: true });
			await fs.mkdir(SONGS, { ...base, recursive: true });
		},
		async list() {
			const { fs, base } = await open();
			const names = (await fs.readDir(SONGS, base)).filter((e) => e.isFile).map((e) => e.name);
			// Copies cut short: never finished, so never in the index.
			for (const name of names.filter((n) => n.endsWith('.part')))
				await fs.remove(`${SONGS}/${name}`, base).catch(() => {});
			return names.filter((n) => !n.endsWith('.part'));
		},
		keepLibrary: (data) => queued(`${DIR}/library.json`, JSON.stringify(data)),
		async library() {
			const raw = await readText(`${DIR}/library.json`);
			try {
				return raw ? JSON.parse(raw) : null;
			} catch {
				return null;
			}
		}
	};
}
