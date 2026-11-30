import { describe, expect, it } from 'vitest';
import { advance, easeOutCubic, settled, type Spring } from './spring';

const DRUM = { stiffness: 210, damping: 24 };

function run(s: Spring, target: number, seconds: number, fps = 60): Spring {
	for (let i = 0; i < seconds * fps; i++) s = advance(s, target, 1 / fps, DRUM);
	return s;
}

describe('advance', () => {
	it('arrives and rests on the target', () => {
		const s = run({ x: 0, v: 0 }, 1, 1.2);
		expect(settled(s, 1)).toBe(true);
	});

	it('overshoots only a little', () => {
		let s: Spring = { x: 0, v: 0 };
		let peak = 0;
		for (let i = 0; i < 120; i++) {
			s = advance(s, 1, 1 / 60, DRUM);
			peak = Math.max(peak, s.x);
		}
		expect(peak).toBeGreaterThan(1);
		expect(peak).toBeLessThan(1.06);
	});

	it('keeps its speed when the target moves on', () => {
		const moving = run({ x: 0, v: 0 }, 1, 0.1);
		expect(moving.v).toBeGreaterThan(0);
		const next = advance(moving, 2, 1 / 60, DRUM);
		// Still going the same way, and faster: no stop, no kick back.
		expect(next.v).toBeGreaterThan(moving.v);
		expect(next.x).toBeGreaterThan(moving.x);
	});

	it('is much the same at any frame rate', () => {
		const a = run({ x: 0, v: 0 }, 1, 0.25, 60);
		const b = run({ x: 0, v: 0 }, 1, 0.25, 120);
		expect(Math.abs(a.x - b.x)).toBeLessThan(0.01);
	});

	it('survives a stalled frame', () => {
		const s = advance({ x: 0, v: 0 }, 1, 5, DRUM);
		expect(Number.isFinite(s.x)).toBe(true);
		expect(s.x).toBeGreaterThan(0);
		expect(s.x).toBeLessThan(1.1);
	});
});

describe('easeOutCubic', () => {
	it('runs from 0 to 1 and stays there', () => {
		expect(easeOutCubic(-1)).toBe(0);
		expect(easeOutCubic(0)).toBe(0);
		expect(easeOutCubic(1)).toBe(1);
		expect(easeOutCubic(3)).toBe(1);
	});
});
