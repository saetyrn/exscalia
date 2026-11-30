// The device's plan, pinned by the fixtures it shares with the server's
// scoring (backend/tests/test_music_cache.py reads them too).
import { describe, expect, it } from 'vitest';
import { plan, DEFAULTS, type Held, type Inventory, type Manifest, type ManifestSong, type Options } from './plan';
import fixtures from './fixtures/plan.json';

type Case = {
	name: string;
	cap: number;
	options?: Options;
	inventory: Inventory;
	manifest: Manifest;
	expect: ReturnType<typeof plan>;
};

describe('plan: the shared fixtures', () => {
	for (const c of (fixtures as { cases: Case[] }).cases) {
		it(c.name, () => {
			expect(plan(c.inventory, c.manifest, c.cap, c.options ?? DEFAULTS)).toEqual(c.expect);
		});
	}
});

/** What the device holds after carrying a plan out. */
function apply(inv: Inventory, p: ReturnType<typeof plan>): Held[] {
	const gone = new Set(p.remove.map((r) => r.id));
	const held = inv.songs
		.filter((h) => !gone.has(h.id))
		.map((h) => (p.promote.includes(h.id) ? { ...h, area: 'earned' as const } : h));
	for (const d of p.download) held.push({ id: d.id, version: d.version, bytes: d.bytes, area: 'earned', played: 0 });
	return held;
}

function random(seed: number) {
	return () => {
		seed = (seed * 1103515245 + 12345) % 2 ** 31;
		return seed / 2 ** 31;
	};
}

describe('plan: what holds for any library', () => {
	it('never leaves a device over its cap, never fetches what it keeps, and settles', () => {
		for (let seed = 1; seed <= 500; seed++) {
			const rnd = random(seed);
			const songs: ManifestSong[] = Array.from({ length: 30 }, (_, i) => {
				const score = Math.round(rnd() * 100) / 10;
				return {
					id: `s${i}`,
					version: `s${i}.mp3:v1`,
					bytes: 1 + Math.floor(rnd() * 9),
					score,
					night: rnd() < 0.8 ? score : null,
					eligible: rnd() < 0.6,
					night_eligible: rnd() < 0.6,
					promoted: rnd() < 0.05,
					listens: 0,
					repeats: 0,
					today: 0
				};
			});
			const man: Manifest = { today: '2026-11-28', night: rnd() < 0.5 ? '2026-11-27' : '2026-11-28', songs };
			const inv: Inventory = {
				night: '2026-11-27',
				full: rnd() < 0.5,
				songs: songs
					.filter(() => rnd() < 0.3)
					.map((s, i) => ({ id: s.id, version: s.version, bytes: s.bytes, area: rnd() < 0.5 ? 'earned' : 'streamed', played: i }))
			};
			const cap = 20 + Math.floor(rnd() * 40);
			const opts = { streamed: 3, keep: 1.5 };
			const p = plan(inv, man, cap, opts);
			const after = apply(inv, p);
			const used = after.reduce((sum, h) => sum + h.bytes, 0);
			expect(used, `seed ${seed}`).toBeLessThanOrEqual(cap);
			const held = new Set(inv.songs.map((h) => h.id));
			expect(p.download.every((d) => !held.has(d.id)), `seed ${seed}`).toBe(true);
			expect(new Set(after.map((h) => h.id)).size, `seed ${seed}`).toBe(after.length);
			// Planned again on what it left, the same night: nothing to do.
			const again = plan({ songs: after, night: p.night, full: p.full }, man, cap, opts);
			expect(again, `seed ${seed}`).toEqual({ remove: [], promote: [], download: [], night: p.night, full: p.full });
		}
	});
});
