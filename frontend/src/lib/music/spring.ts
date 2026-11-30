// A damped spring for the Music page's motion (the drum's turn). A CSS
// transition starts again from rest each time its target moves, which shows
// as a kick at every step of a fast turn; a spring keeps its speed when the
// target changes, so a turn of several steps is one movement.

export interface Spring {
	x: number;
	v: number;
}

export interface SpringOptions {
	/** How hard it pulls toward the target. */
	stiffness: number;
	/** How fast it loses speed. 2 * sqrt(stiffness) settles without overshoot. */
	damping: number;
}

const STEP = 1 / 240;

/** Advance `s` toward `target` by `dt` seconds. A long frame is taken in
 * small steps (and no more than a quarter second of them), so a stall
 * neither overshoots wildly nor blows up. */
export function advance(s: Spring, target: number, dt: number, o: SpringOptions): Spring {
	let { x, v } = s;
	let left = Math.min(Math.max(dt, 0), 0.25);
	while (left > 1e-9) {
		const h = Math.min(STEP, left);
		v += (o.stiffness * (target - x) - o.damping * v) * h;
		x += v * h;
		left -= h;
	}
	return { x, v };
}

/** Close enough, and slow enough, to stop on the target. */
export function settled(s: Spring, target: number, within = 0.001): boolean {
	return Math.abs(target - s.x) < within && Math.abs(s.v) < within * 10;
}

export const easeOutCubic = (t: number) => 1 - Math.pow(1 - Math.min(1, Math.max(0, t)), 3);
