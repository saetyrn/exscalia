// The songs this device keeps offline (MUSIC.md 6). What to keep is
// plan.ts's work, from the server's manifest; this carries it out: it
// downloads and drops, keeps a copy of each song played through (the
// streamed area), hands the player a local copy to play, and tells the
// server what it holds. store.ts holds the files: Cache Storage on the web
// and the phone, the app's own data folder in the desktop app.
//
// A sync runs at most ten minutes; what is left waits for the next one, and
// the server has OMNIA say so. On a phone the first big fill waits for "Fill
// now" (the web cannot tell Wi-Fi from mobile data). The service worker
// spares caches named exscalia-music*. The last library listing is kept too,
// so the app opened without a connection can still play what it holds.
import { isDesktop } from '$lib/runtime';
import { cacheApi } from '../api';
import { DEVICE_ID, deviceName } from '../device';
import { keepLibraryWith, library, streamUrl } from '../library.svelte';
import { refreshToken } from '../links';
import { losslessOn } from '../settings';
import type { MusicLibrary } from '../types';
import { plan, DEFAULTS, type Download, type Held, type Manifest } from './plan';
import { browserStore, diskStore, emptyIndex, readJson, writeJson, type Index, type SongStore } from './store';

const SETTINGS_KEY = 'exscalia.music.offline.settings';
const GB = 1024 ** 3;
const SYNC_EVERY = 30 * 60_000;
const FIRST_SYNC = 20_000;

type Settings = { on: boolean; capGb: number; filled: boolean };
type Client = NonNullable<Manifest['client']>;

const browser = typeof window !== 'undefined';
export const isPhone = browser && /iPhone|Android.+Mobile/.test(navigator.userAgent);

/** Download in order until done, a failure (offline, storage full: the next
 * sync tries again), or `limit` ms after `started`. */
export async function carryOut(
	todo: Download[],
	get: (d: Download) => Promise<boolean>,
	opts: { started: number; limit: number; now?: () => number; step?: (done: number) => void }
): Promise<{ left: Download[]; timedOut: boolean }> {
	const now = opts.now ?? Date.now;
	for (let i = 0; i < todo.length; i++) {
		if (now() - opts.started > opts.limit) return { left: todo.slice(i), timedOut: true };
		if (!(await get(todo[i]))) return { left: todo.slice(i), timedOut: false };
		opts.step?.(i + 1);
	}
	return { left: [], timedOut: false };
}

export class Offline {
	readonly available: boolean;
	settings = $state<Settings>(readJson(SETTINGS_KEY, { on: true, capGb: 5, filled: false }));
	#store: SongStore;
	/** What is held, as plan.ts reads it. */
	#index: Index;
	/** The index read from the store (at once on the web, from disk in the app). */
	#ready: Promise<void>;
	#client: Client = { cap_bytes: 5 * GB, streamed_songs: DEFAULTS.streamed, keep_ratio: DEFAULTS.keep, sync_minutes: 10 };

	used = $state(0);
	streamedCount = $state(0);
	earnedCount = $state(0);
	quota = $state<number | null>(null);
	syncing = $state(false);
	progress = $state<{ done: number; total: number } | null>(null);
	/** Bytes the phone's first fill waits to download until "Fill now". */
	waiting = $state(0);
	lastSync = $state<number | null>(null);
	error = $state<string | null>(null);

	#opened: { id: string; url: string } | null = null;
	#keeping = new Set<string>();
	#fetching = new Map<string, Promise<Held | null>>();
	#started = false;

	constructor(store: SongStore, available = browser && (isDesktop || 'caches' in window)) {
		this.available = available;
		this.#store = store;
		this.#index = store.peek() ?? emptyIndex();
		this.#count();
		this.#ready = this.available ? this.#load() : Promise.resolve();
	}

	/** Read the index; on disk, square it with the files actually there. */
	async #load() {
		try {
			const index = (await this.#store.load()) ?? emptyIndex();
			const files = await this.#store.list();
			if (files) {
				const have = new Set(files);
				for (const id of Object.keys(index.songs)) if (!have.has(id)) delete index.songs[id];
				for (const id of files) if (!index.songs[id]) await this.#store.remove(id).catch(() => {});
			}
			this.#index = index;
			this.#save();
		} catch (err) {
			this.error = err instanceof Error ? err.message : String(err);
		}
	}

	/** Settled once the index is read (and, on disk, checked). */
	get ready(): Promise<void> {
		return this.#ready;
	}

	get on() {
		return this.available && this.settings.on;
	}

	/** The cap in effect: the owner's, within what the browser allows. */
	get cap(): number {
		const wanted = Math.max(0.1, this.settings.capGb) * GB;
		return this.quota ? Math.min(wanted, Math.floor(this.quota * 0.8)) : wanted;
	}

	holds(id: string): boolean {
		return this.on && !!this.#index.songs[id];
	}

	/** A local copy already opened for playing, or null. */
	url(id: string): string | null {
		return this.#opened?.id === id ? this.#opened.url : null;
	}

	/** Open a held song for playing; the last one opened is let go. */
	async open(id: string): Promise<string | null> {
		if (!this.holds(id)) return null;
		try {
			const blob = await this.#store.blob(id, this.#index.songs[id].type);
			if (!blob) {
				await this.forget(id);
				return null;
			}
			const url = URL.createObjectURL(blob);
			if (this.#opened) URL.revokeObjectURL(this.#opened.url);
			this.#opened = { id, url };
			return url;
		} catch {
			return null;
		}
	}

	/** A held song was played here: newest in the streamed area. */
	played(id: string) {
		const held = this.#index.songs[id];
		if (!held) return;
		held.played = Date.now();
		this.#save();
	}

	/** A song played through: keep a copy in the streamed area. */
	async keep(id: string) {
		if (!this.on || this.#index.songs[id] || this.#keeping.has(id)) return;
		const song = library.songs[id];
		if (!song || song.missing || song.trashed) return;
		this.#keeping.add(id);
		try {
			await this.#ready;
			if (this.#index.songs[id]) return;
			const held = await this.#download(id, 'streamed');
			if (!held) return;
			// The streamed area turns over freely: the oldest plays go first,
			// past its hundred songs or the cap.
			const streamed = Object.values(this.#index.songs)
				.filter((h) => h.area === 'streamed')
				.sort((a, b) => b.played - a.played);
			for (const old of streamed.slice(this.#client.streamed_songs)) await this.#drop(old.id);
			const left = streamed.slice(0, this.#client.streamed_songs).reverse();
			while (this.#total() > this.cap && left.length > 1) await this.#drop(left.shift()!.id);
		} finally {
			this.#keeping.delete(id);
		}
	}

	/** A copy that would not play: dropped, so the song streams. */
	async forget(id: string) {
		await this.#drop(id);
	}

	async clear() {
		if (!this.available) return;
		await this.#ready;
		if (this.#opened) URL.revokeObjectURL(this.#opened.url);
		this.#opened = null;
		await this.#store.clear();
		this.#index = emptyIndex();
		this.settings.filled = false;
		this.#save();
		this.#saveSettings();
		void this.#report(0, 0, false);
	}

	setOn(on: boolean) {
		this.settings.on = on;
		this.#saveSettings();
		if (on) void this.sync();
	}

	setCap(gb: number) {
		if (!Number.isFinite(gb) || gb <= 0) return;
		this.settings.capGb = Math.round(gb * 10) / 10;
		this.#saveSettings();
		void this.sync();
	}

	/** Fetch the manifest, plan, and carry the plan out for at most the
	 * server's sync minutes. `fillNow` lets a phone's first fill run. */
	async sync(opts: { fillNow?: boolean } = {}) {
		if (!this.on || this.syncing) return;
		if (browser && navigator.onLine === false) return;
		this.syncing = true;
		this.error = null;
		const started = Date.now();
		try {
			await this.#ready;
			await this.#estimate();
			// The app's links carry a signed token (links.ts): have one first.
			await refreshToken();
			const man = await cacheApi.manifest(losslessOn());
			if (man.client) this.#client = man.client;
			const p = plan(
				{ songs: Object.values(this.#index.songs), night: this.#index.night, full: this.#index.full },
				man,
				this.cap,
				{ streamed: this.#client.streamed_songs, keep: this.#client.keep_ratio }
			);
			for (const r of p.remove) await this.#drop(r.id);
			for (const id of p.promote) if (this.#index.songs[id]) this.#index.songs[id].area = 'earned';
			this.#save();
			if (opts.fillNow) {
				this.settings.filled = true;
				this.#saveSettings();
			}
			// A phone's first fill waits to be asked; what was played more
			// than five times today never waits.
			const promoted = new Set(man.songs.filter((s) => s.promoted).map((s) => s.id));
			let todo = p.download;
			this.waiting = 0;
			if (isPhone && !this.settings.filled) {
				const held = todo.filter((d) => !promoted.has(d.id));
				this.waiting = held.reduce((sum, d) => sum + d.bytes, 0);
				todo = todo.filter((d) => promoted.has(d.id));
			}
			this.progress = { done: 0, total: todo.length };
			const { left, timedOut } = await carryOut(todo, async (d) => !!(await this.#download(d.id, 'earned')), {
				started,
				limit: this.#client.sync_minutes * 60_000,
				step: (done) => (this.progress = { done, total: todo.length })
			});
			const leftBytes = left.reduce((sum, d) => sum + d.bytes, 0);
			// The ranking counts as applied only once all of it is here, so an
			// unfinished sync picks up where it stopped.
			if (!left.length && !this.waiting) {
				this.#index.night = p.night;
				this.#index.full = p.full;
				this.#save();
			}
			this.lastSync = Date.now();
			await this.#report(left.length, leftBytes, timedOut);
		} catch (err) {
			this.error = err instanceof Error ? err.message : String(err);
		} finally {
			this.syncing = false;
			this.progress = null;
		}
	}

	/** Syncs: soon after the app opens, every half hour it is in view, when
	 * the network comes back and after the night shift. */
	start(): () => void {
		if (!this.available || this.#started) return () => {};
		this.#started = true;
		void this.#estimate();
		const first = setTimeout(() => void this.sync(), FIRST_SYNC);
		const every = setInterval(() => {
			if (document.visibilityState === 'visible') void this.sync();
		}, SYNC_EVERY);
		const online = () => void this.sync();
		const live = (event: Event) => {
			const detail = (event as CustomEvent<{ type?: string; path?: string }>).detail;
			if (detail?.type === 'music' && detail.path === 'music/cache') setTimeout(() => void this.sync(), 5_000);
		};
		window.addEventListener('online', online);
		window.addEventListener('exscalia:live', live);
		return () => {
			clearTimeout(first);
			clearInterval(every);
			window.removeEventListener('online', online);
			window.removeEventListener('exscalia:live', live);
			this.#started = false;
		};
	}

	/** The last library listing, for opening without a connection. */
	keepLibrary(data: MusicLibrary) {
		if (this.on) void this.#store.keepLibrary(data).catch(() => {});
	}

	async library(): Promise<MusicLibrary | null> {
		if (!this.on) return null;
		await this.#ready;
		if (!Object.keys(this.#index.songs).length) return null;
		return this.#store.library().catch(() => null);
	}

	// -- storage ---------------------------------------------------------------------------

	/** One download per song at a time: a song played through while a sync
	 * fetches it is fetched once. */
	#download(id: string, area: Held['area']): Promise<Held | null> {
		const running = this.#fetching.get(id);
		if (running)
			return running.then((held) => {
				if (held && area === 'earned' && this.#index.songs[id]) {
					this.#index.songs[id].area = 'earned';
					this.#save();
				}
				return held && this.#index.songs[id] ? this.#index.songs[id] : held;
			});
		const job = this.#fetch(id, area).finally(() => this.#fetching.delete(id));
		this.#fetching.set(id, job);
		return job;
	}

	async #fetch(id: string, area: Held['area']): Promise<Held | null> {
		try {
			const res = await fetch(streamUrl(id), { credentials: 'same-origin' });
			if (!res.ok || res.status !== 200) return null;
			const version = res.headers.get('x-music-version') ?? '';
			const type = res.headers.get('content-type') ?? undefined;
			const stored = await this.#store.put(id, res);
			const bytes = stored || Number(version.split(':').pop() || 0);
			const held: Held = { id, version, bytes, area, played: area === 'streamed' ? Date.now() : 0, type };
			this.#index.songs[id] = held;
			this.#save();
			if (!isDesktop && navigator.storage?.persist) void navigator.storage.persist().catch(() => {});
			return held;
		} catch (err) {
			// QuotaExceededError lands here too, and a full disk.
			this.error = err instanceof Error ? err.message : String(err);
			return null;
		}
	}

	async #drop(id: string) {
		if (!this.#index.songs[id]) return;
		delete this.#index.songs[id];
		this.#save();
		if (this.#opened?.id === id) {
			URL.revokeObjectURL(this.#opened.url);
			this.#opened = null;
		}
		try {
			await this.#store.remove(id);
		} catch {
			/* gone already */
		}
	}

	/** The browser's quota; the desktop app's disk has none to ask. */
	async #estimate() {
		if (isDesktop) return;
		try {
			const estimate = await navigator.storage?.estimate?.();
			this.quota = estimate?.quota ?? null;
		} catch {
			this.quota = null;
		}
	}

	async #report(left: number, leftBytes: number, timedOut: boolean) {
		try {
			await cacheApi.report({
				device: DEVICE_ID,
				name: deviceName(),
				cap: this.cap,
				used: this.#total(),
				songs: Object.values(this.#index.songs).map((h) => ({ id: h.id, area: h.area })),
				left,
				left_bytes: leftBytes,
				timed_out: timedOut
			});
		} catch {
			/* the next sync reports again */
		}
	}

	#total() {
		return Object.values(this.#index.songs).reduce((sum, h) => sum + h.bytes, 0);
	}

	#count() {
		const held = Object.values(this.#index.songs);
		this.used = held.reduce((sum, h) => sum + h.bytes, 0);
		this.streamedCount = held.filter((h) => h.area === 'streamed').length;
		this.earnedCount = held.length - this.streamedCount;
	}

	#save() {
		void this.#store.save(this.#index);
		this.#count();
	}

	#saveSettings() {
		writeJson(SETTINGS_KEY, this.settings);
	}
}

export const offline = new Offline(isDesktop ? diskStore() : browserStore);
keepLibraryWith(offline);
