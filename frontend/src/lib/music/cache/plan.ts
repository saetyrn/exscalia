// What one device keeps offline (MUSIC.md 6), worked out from the server's
// manifest (backend/app/music_cache.py) and what the device already holds.
// Pure: no clock, no storage, no network. The shared fixtures in ./fixtures
// pin it together with the server's scoring.
//
// Two areas share the cap. Streamed: the last 100 songs this device played,
// newest kept. Earned: the rest of the cap, songs that earned a place by
// listening, ranked by score. A song played more than five times today is
// promoted to earned at once, its room taken from the streamed area. Until
// the earned area is first full it fills continuously on today's scores;
// after that it changes only when a new night's ranking arrives, and a song
// it holds gives way only to one scoring `keep` (1.5) times as much.

export type ManifestSong = {
	id: string;
	version: string;
	bytes: number;
	score: number;
	night: number | null;
	eligible: boolean;
	night_eligible: boolean;
	promoted: boolean;
	listens: number;
	repeats: number;
	today: number;
};

export type Manifest = {
	today: string;
	night: string | null;
	songs: ManifestSong[];
	client?: { cap_bytes: number; streamed_songs: number; keep_ratio: number; sync_minutes: number };
};

export type Area = 'streamed' | 'earned';

/** A song the device holds. `played` orders the streamed area (ms); `type`
 * is the stored file's content type (the desktop app's files carry none). */
export type Held = { id: string; version: string; bytes: number; area: Area; played: number; type?: string };

export type Inventory = {
	songs: Held[];
	/** The night ranking last applied. */
	night: string | null;
	/** Whether the earned area has been full once. */
	full: boolean;
};

export type Removal = { id: string; why: 'gone' | 'replaced' | 'old' | 'room' | 'outranked' };
export type Download = { id: string; version: string; bytes: number };

export type Plan = {
	remove: Removal[];
	/** Streamed songs that move to earned where they are. */
	promote: string[];
	/** Earned songs to fetch, most wanted first. */
	download: Download[];
	night: string | null;
	full: boolean;
};

export type Options = { streamed: number; keep: number };

export const DEFAULTS: Options = { streamed: 100, keep: 1.5 };

const total = (songs: { bytes: number }[]) => songs.reduce((sum, s) => sum + s.bytes, 0);

export function plan(inv: Inventory, man: Manifest, cap: number, opts: Options = DEFAULTS): Plan {
	const songs = new Map(man.songs.map((s) => [s.id, s]));
	const remove: Removal[] = [];
	const promote: string[] = [];
	const download: Download[] = [];
	const want = (s: ManifestSong) => download.push({ id: s.id, version: s.version, bytes: s.bytes });
	const asHeld = (s: ManifestSong): Held => ({ id: s.id, version: s.version, bytes: s.bytes, area: 'earned', played: 0 });

	// Deleted songs go first. A replaced file (a new copy, Lossless switched)
	// is fetched again if the song keeps its earned place, else dropped.
	let streamed: Held[] = [];
	let earned: Held[] = [];
	for (const h of inv.songs) {
		const s = songs.get(h.id);
		if (!s) {
			remove.push({ id: h.id, why: 'gone' });
		} else if (s.version !== h.version) {
			remove.push({ id: h.id, why: 'replaced' });
			if (h.area === 'earned') {
				want(s);
				earned.push(asHeld(s));
			}
		} else (h.area === 'earned' ? earned : streamed).push(h);
	}

	// The streamed area: the newest plays. What falls out may still be
	// chosen for earned below, and then moves instead of going.
	streamed.sort((a, b) => b.played - a.played);
	// Songs this plan lets go: a later choice for earned takes them back
	// where they are instead of fetching them again.
	const spare: Held[] = streamed.slice(opts.streamed);
	for (const h of spare) remove.push({ id: h.id, why: 'old' });
	streamed = streamed.slice(0, opts.streamed);

	const has = new Set(earned.map((h) => h.id));
	const scoreOf = (id: string, live: boolean) => {
		const s = songs.get(id);
		return s ? (live ? s.score : (s.night ?? 0)) : 0;
	};
	// A streamed song chosen for earned moves where it is: no download.
	const take = (s: ManifestSong): boolean => {
		const here = streamed.find((h) => h.id === s.id) ?? spare.find((h) => h.id === s.id);
		if (here) {
			streamed = streamed.filter((h) => h !== here);
			const dropped = remove.findIndex((r) => r.id === s.id && (r.why === 'old' || r.why === 'room'));
			if (dropped >= 0) remove.splice(dropped, 1);
			earned.push({ ...here, area: 'earned' });
			promote.push(s.id);
		} else {
			earned.push(asHeld(s));
			want(s);
		}
		has.add(s.id);
		return !here;
	};

	const used = () => total(streamed) + total(earned);
	const promoted = new Set(man.songs.filter((s) => s.promoted).map((s) => s.id));
	// Over the cap (it was lowered, or the streamed area grew): the streamed
	// area gives way first, oldest out; then earned, lowest score first,
	// promoted songs last of all.
	const shed = (live: boolean) => {
		while (used() > cap && streamed.length) {
			const oldest = streamed.pop()!;
			spare.push(oldest);
			remove.push({ id: oldest.id, why: 'room' });
		}
		while (used() > cap) {
			const victim = [...earned].sort(
				(a, b) =>
					Number(promoted.has(a.id)) - Number(promoted.has(b.id)) || scoreOf(a.id, live) - scoreOf(b.id, live)
			)[0];
			if (!victim) break;
			earned = earned.filter((h) => h !== victim);
			has.delete(victim.id);
			const pending = download.findIndex((d) => d.id === victim.id);
			if (pending >= 0) download.splice(pending, 1);
			else {
				spare.push(victim);
				remove.push({ id: victim.id, why: 'room' });
			}
		}
	};
	shed(!inv.full);

	// Played more than five times today: kept at once, whatever the ranking,
	// its room taken from the streamed area (oldest first), never from an
	// earned song. One that cannot fit even then waits.
	// Asked again after the ranking, which may have made room.
	const promotions = () => {
		for (const s of man.songs.filter((s) => promoted.has(s.id)).sort((a, b) => b.score - a.score)) {
			if (has.has(s.id)) continue;
			if (streamed.some((h) => h.id === s.id)) {
				take(s);
				continue;
			}
			if (used() - total(streamed) + s.bytes > cap) continue;
			while (used() + s.bytes > cap) {
				const oldest = streamed.pop()!;
				spare.push(oldest);
				remove.push({ id: oldest.id, why: 'room' });
			}
			take(s);
		}
	};
	promotions();

	let full = inv.full;
	const rerank = !inv.full || man.night !== inv.night;
	if (rerank) {
		const live = !inv.full;
		const wanted = man.songs
			.filter((s) => !has.has(s.id) && (live ? s.eligible : s.night_eligible))
			.sort((a, b) => scoreOf(b.id, live) - scoreOf(a.id, live));
		for (const s of wanted) {
			if (streamed.some((h) => h.id === s.id)) {
				take(s); // already here: costs nothing
				continue;
			}
			if (used() + s.bytes <= cap) {
				take(s);
				continue;
			}
			full = true;
			if (live) continue; // filling: a smaller song may still fit
			// A new night: the held songs it beats by `keep`, weakest first,
			// make room if they free enough.
			const beats = scoreOf(s.id, false);
			if (beats <= 0) continue;
			const weaker = earned
				.filter((h) => !promoted.has(h.id) && scoreOf(h.id, false) * opts.keep <= beats)
				.sort((a, b) => scoreOf(a.id, false) - scoreOf(b.id, false));
			const out: Held[] = [];
			for (const h of weaker) {
				if (used() - total(out) + s.bytes <= cap) break;
				out.push(h);
			}
			if (used() - total(out) + s.bytes > cap) continue;
			for (const h of out) {
				earned = earned.filter((e) => e !== h);
				has.delete(h.id);
				const pending = download.findIndex((d) => d.id === h.id);
				if (pending >= 0) download.splice(pending, 1);
				else remove.push({ id: h.id, why: 'outranked' });
			}
			take(s);
		}
	}

	promotions();
	shed(!full);

	// Deleted songs first, then the rest in the order they were decided.
	const order: Removal['why'][] = ['gone', 'replaced', 'old', 'room', 'outranked'];
	remove.sort((a, b) => order.indexOf(a.why) - order.indexOf(b.why));
	return { remove, promote, download, night: man.night, full };
}
