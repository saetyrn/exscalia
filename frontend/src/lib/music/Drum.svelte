<!--
	The Music page's drum: saetyrn.com's revolving menu (MUSIC.md section 5),
	on the arc geometry Recipes already uses (lib/recipes/carousel.ts). The
	focused entry sits large and dark in stretched serif, sized from the
	drum's box; its neighbours tilt back, fade and go out of focus (the
	owner's reference, Nov 29). The wheel turns it a step per gesture; a vertical drag or
	swipe turns it too; a click on the focused entry opens it, on another
	entry focuses it. Every entry is a drop target (the page decides what a
	drop means).

	`dense` is the same drum for an opened entry's songs (the owner, Nov 29):
	smaller words, bunched closer, more of them in sight, the focused one's
	artist and length under it, a More button beside that for its menu, and
	entries that can be dragged (to reorder, or onto the path).

	Motion (the owner, Nov 29: the turns were jittery): the drum's position is
	a number on a spring (spring.ts) that chases `index`, and every entry is
	laid out for that position each frame. A turn of several steps is one
	movement, where a CSS transition started again from rest at every step.
	At rest the layout is exactly the one `place` gives for the focus, so the
	words still never overlap. A drum arrives with its words settling in from
	a little further out, the focus first.

	The caption under the focused entry is out of the flow. In it, it made
	the entry's box taller the moment the focus moved, and the entry, centred
	on its box, jumped by half a caption mid-turn (the owner saw the songs
	"adjust mid transition"). The focus's lift to make room for its caption
	is now part of the layout (`lift`), and grows as the entry comes in.
-->
<script lang="ts" generics="T extends { key: string; label: string }">
	import { onMount, untrack } from 'svelte';
	import Glyph from '$lib/Glyph.svelte';
	import { clamp, createWheelStepper, geometry, itemLayout, itemTransform } from '$lib/recipes/carousel';
	import type { Entry } from './entries';
	import { advance, easeOutCubic, settled, type Spring } from './spring';

	let {
		entries,
		index = $bindable(0),
		compact = false,
		dense = false,
		label = 'Music',
		caption = entryCaption,
		dropKey = null,
		onopen,
		onmenu,
		ondragover,
		ondragleave,
		ondrop,
		draggable,
		ondragstart,
		ondragend,
		wheelTarget,
		inset = null
	}: {
		entries: T[];
		index?: number;
		compact?: boolean;
		dense?: boolean;
		/** The listbox's name. */
		label?: string;
		/** The line under the focused entry. */
		caption?: (entry: T) => string;
		/** The entry a drag is over, drawn as a drop target. */
		dropKey?: string | null;
		onopen: (entry: T) => void;
		onmenu?: (event: MouseEvent, entry: T) => void;
		ondragover?: (event: DragEvent, entry: T) => void;
		ondragleave?: (entry: T) => void;
		ondrop?: (event: DragEvent, entry: T) => void;
		/** Which entries can be dragged. */
		draggable?: (entry: T) => boolean;
		ondragstart?: (event: DragEvent, entry: T) => void;
		ondragend?: () => void;
		wheelTarget?: HTMLElement | null;
		/** How far across its box (a fraction) the words start; without it, 24px in. */
		inset?: number | null;
	} = $props();

	function entryCaption(item: T): string {
		const e = item as unknown as Entry;
		const what =
			e.kind === 'playlists'
				? `${e.count} playlist${e.count === 1 ? '' : 's'}`
				: e.kind === 'recent'
					? 'played and added'
					: `${e.count} song${e.count === 1 ? '' : 's'}`;
		return `${what}${e.deeper ? '  ›' : ''}`;
	}

	let box = $state<HTMLDivElement>();
	let width = $state(0);
	let height = $state(0);
	const anchor = $derived(compact ? 0 : inset == null ? 24 : width * inset);
	const room = $derived(compact ? width - 40 : width - anchor - 24);
	// One size for the drum, from its box: a tenth of its height (stretched
	// 2.2 times on screen), or what an eight-letter name fits across. A long
	// name shrinks below it to fit.
	// Dense (songs): about two fifths of that, for names about twelve letters long.
	const base = $derived(
		dense
			? clamp(Math.min(height * (compact ? 0.055 : 0.042), room / (12 * 0.42)), 14, 52)
			: clamp(Math.min(height * (compact ? 0.11 : 0.1), room / (8 * 0.42)), 20, compact ? 56 : 140)
	);
	// The arc's spacing grows with the box as the words do; geometry() stops
	// at the size Recipes needs. Dense turns a smaller step per entry.
	const g = $derived.by(() => {
		const shared = geometry(width, height, compact);
		const radius = compact ? shared.radius : Math.max(180, height * 0.55);
		return { ...shared, radius, step: dense ? (compact ? 0.23 : 0.15) : shared.step };
	});
	const reach = $derived(dense ? 7 : 4);
	const scaleAt = (offset: number) => 1 - Math.min(Math.abs(offset), dense ? 6 : 3) * (dense ? 0.035 : 0.08);

	// Words never overlap (the owner, Nov 29). How far an entry reaches above
	// and below its centre on screen: its title box (line height 0.8 and
	// 0.12em padding each side, a 1px border) stretched by `stretch` about
	// its middle, times its scale; the focused one also carries its caption
	// below (its margin, and the More button or a line of text). The drum's
	// slant lowers a word's far end below the focus (raises it above), by its
	// width times the sine of the slant. Its turn and tilt bring that end
	// nearer, and the drum's perspective (1000px, from its middle) then moves
	// it out from the middle by that much more: `near` is the factor.
	const PERSPECTIVE = 1000;
	const captionHeight = $derived(dense && onmenu ? (compact ? 44 : 28) : 14);

	// -- motion ---------------------------------------------------------------------

	// A touch under critical damping: it settles in about 0.4 s and passes
	// the mark by about a hundredth of a step.
	const TURN = { stiffness: 210, damping: 24 };
	const INTRO_MS = 420;
	const INTRO_STAGGER = 40;
	let pos = $state(untrack(() => index));
	/** Milliseconds since the drum arrived; Infinity once its words are in. */
	let introAt = $state(Infinity);
	let spring: Spring = { x: untrack(() => index), v: 0 };
	let raf = 0;
	let lastFrame = 0;
	const still = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

	function frame(now: number) {
		raf = 0;
		// A stalled frame counts as two at most: the turn slows, it does not jump.
		const dt = Math.min((now - lastFrame) / 1000, 1 / 30);
		lastFrame = now;
		const target = index;
		spring = advance(spring, target, dt, TURN);
		if (settled(spring, target)) spring = { x: target, v: 0 };
		pos = spring.x;
		if (introAt !== Infinity) {
			introAt += dt * 1000;
			if (introAt > INTRO_MS + (reach + 1) * INTRO_STAGGER) introAt = Infinity;
		}
		if (spring.x !== target || introAt !== Infinity) raf = requestAnimationFrame(frame);
	}
	function run() {
		if (raf) return;
		lastFrame = performance.now();
		raf = requestAnimationFrame(frame);
	}
	$effect(() => {
		const target = index;
		if (still()) {
			spring = { x: target, v: 0 };
			pos = target;
		} else if (spring.x !== target) run();
	});
	onMount(() => {
		if (!still()) {
			introAt = 0;
			run();
		}
		return () => cancelAnimationFrame(raf);
	});

	// The two resting layouts the drum is between.
	const lastIndex = $derived(Math.max(0, entries.length - 1));
	const lower = $derived(clamp(Math.floor(pos), 0, lastIndex));
	const upper = $derived(Math.min(lower + 1, lastIndex));
	const frac = $derived(clamp(pos - lower, 0, 1));
	// Only the entries near the focus are in the page at all.
	const windowed = $derived.by(() => {
		const from = Math.max(0, lower - reach - 1);
		return entries.slice(from, upper + reach + 2).map((entry, k) => ({ entry, i: from + k }));
	});
	function reachOf(i: number, offset: number): { toward: number; away: number; near: number } {
		const size = fontSize(entries[i].label);
		const titleBox = 1.04 * size + 2;
		const stretched = titleBox * g.stretch;
		if (offset === 0) {
			const below = 0.8 * size * ((g.stretch - 1) / 2) + 6 + captionHeight;
			const layoutHeight = titleBox + below;
			// The focus: "toward" is up, "away" is down here.
			return { toward: layoutHeight / 2 + (stretched - titleBox) / 2, away: layoutHeight / 2, near: 1 };
		}
		const l = itemLayout(offset, g);
		const sin = (deg: number) => Math.abs(Math.sin((deg * Math.PI) / 180));
		const wide = Math.min(room, Math.max(5, entries[i].label.trim().length) * 0.42 * size) * scaleAt(offset);
		const half = (stretched / 2) * scaleAt(offset);
		const z = wide * sin(l.rotateY) + half * sin(l.rotateX);
		return { toward: half, away: half + wide * sin(l.rotateZ), near: PERSPECTIVE / (PERSPECTIVE - z) };
	}
	// Each entry sits where the arc puts it, or further out if that would
	// touch the one before it: a gap of 8px (14 on the big drum) plus its
	// blur. `placed` keeps each one's centre and how far out from the drum's
	// middle it reaches on screen.
	type Placed = Map<number, { y: number; edge: number }>;
	function place(index: number): Placed {
		const out: Placed = new Map();
		const focus = index >= 0 && index < entries.length ? reachOf(index, 0) : { toward: 0, away: 0, near: 1 };
		out.set(0, { y: 0, edge: 0 });
		const gap = dense ? 8 : 14;
		for (const dir of [1, -1]) {
			// How far out the last one reaches: below the focus its caption, above it its title.
			let edge = dir > 0 ? focus.away : focus.toward;
			for (let k = 1; k <= reach; k++) {
				const cur = index + dir * k;
				if (cur < 0 || cur >= entries.length) break;
				const r = reachOf(cur, dir * k);
				const y = Math.max(edge + gap + blur(dir * k) + r.toward, Math.abs(itemLayout(dir * k, g).y));
				edge = (y + r.away) * r.near;
				out.set(dir * k, { y: dir * y, edge });
			}
		}
		return out;
	}
	const placedLower = $derived(place(lower));
	const placedUpper = $derived(upper === lower ? placedLower : place(upper));
	// And every word stays inside the drum's box, clear of the way back over
	// the song drum's top: one that would not fit is left out (they are the
	// faintest).
	function inBox(placed: Placed, offset: number): boolean {
		if (offset === 0) return true;
		const p = placed.get(offset);
		if (!p) return false;
		// The way back is 32px tall (44 on phones).
		return p.edge <= height / 2 - (offset < 0 && dense ? (compact ? 48 : 36) : 4);
	}
	const seen = (placed: Placed, offset: number) => (Math.abs(offset) <= reach && inBox(placed, offset) ? 1 : 0);
	const restY = (placed: Placed, offset: number) => placed.get(offset)?.y ?? itemLayout(offset, g).y;

	/** How far the focused entry's title sits above the middle, to make room
	 * for its caption: half of what hangs below it, which is the caption, its
	 * margin, and the 6px the box's gap put between them when it was in the flow. */
	const lift = (i: number) => (0.8 * fontSize(entries[i].label) * ((g.stretch - 1) / 2) + 12 + captionHeight) / 2;

	/** Entry `i` as the drum stands now: between its places in the two
	 * resting layouts, fading if only one of them shows it. */
	function itemAt(i: number): { transform: string; opacity: number; blur: number; depth: number } | null {
		const show = seen(placedLower, i - lower) * (1 - frac) + seen(placedUpper, i - upper) * frac;
		if (show <= 0) return null;
		const offset = i - pos;
		const l = itemLayout(offset, g);
		// Past either end the spring carries on a little; so does the arc.
		const over = l.y - itemLayout(i - (lower + frac), g).y;
		let y = restY(placedLower, i - lower) * (1 - frac) + restY(placedUpper, i - upper) * frac + over;
		y -= lift(i) * Math.max(0, 1 - Math.abs(offset));
		let opacity = (dense ? Math.max(0, 1 - Math.abs(offset) * 0.15) : l.opacity) * show;
		if (introAt !== Infinity) {
			const k = easeOutCubic((introAt - Math.abs(i - index) * INTRO_STAGGER) / INTRO_MS);
			y *= 1 + (1 - k) * 0.22;
			opacity *= k;
		}
		return {
			transform: itemTransform({ ...l, y, scale: dense ? scaleAt(offset) : l.scale }),
			opacity,
			blur: blur(offset),
			depth: Math.round(Math.abs(offset))
		};
	}

	function step(delta: number) {
		index = clamp(index + delta, 0, Math.max(0, entries.length - 1));
	}

	$effect(() => {
		if (index > entries.length - 1) index = Math.max(0, entries.length - 1);
	});

	// The wheel turns the drum a step per gesture stride, as on saetyrn.com.
	$effect(() => {
		const target = wheelTarget ?? box;
		if (!target) return;
		const stepper = createWheelStepper();
		const onWheel = (e: WheelEvent) => {
			if (e.ctrlKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
			e.preventDefault();
			const dir = stepper(e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY, performance.now());
			if (dir) step(dir);
		};
		target.addEventListener('wheel', onWheel, { passive: false });
		return () => target.removeEventListener('wheel', onWheel);
	});

	// A vertical drag or swipe: a step per 64 px of travel.
	let drag: { y: number; moved: boolean } | null = null;
	function onPointerDown(e: PointerEvent) {
		if (e.button !== 0) return;
		drag = { y: e.clientY, moved: false };
	}
	function onPointerMove(e: PointerEvent) {
		if (!drag) return;
		const dy = e.clientY - drag.y;
		if (Math.abs(dy) >= 64) {
			step(dy < 0 ? 1 : -1);
			drag = { y: e.clientY, moved: true };
		}
	}
	function onPointerUp() {
		setTimeout(() => (drag = null), 0);
	}

	function onClick(i: number) {
		if (drag?.moved) return;
		if (i === index) onopen(entries[i]);
		else index = i;
	}

	function fontSize(name: string): number {
		const chars = Math.max(5, name.trim().length);
		return clamp(room / (chars * 0.42), dense ? 14 : 20, base);
	}
	const blur = (offset: number) => Math.min(Math.abs(offset) * base * (dense ? 0.025 : 0.03), dense ? 4 : 8);
</script>

<div
	class="drum"
	class:compact
	class:dense
	bind:this={box}
	bind:clientWidth={width}
	bind:clientHeight={height}
	role="listbox"
	tabindex="-1"
	aria-label={label}
	aria-activedescendant={entries[index] ? `drum-${entries[index].key}` : undefined}
	onpointerdown={onPointerDown}
	onpointermove={onPointerMove}
	onpointerup={onPointerUp}
	onpointercancel={onPointerUp}
>
	{#each windowed as { entry, i } (entry.key)}
		{@const item = itemAt(i)}
		{#if item}
			<div
				id="drum-{entry.key}"
				class="item"
				class:focused={i === index}
				class:drop={dropKey === entry.key}
				role="option"
				tabindex="-1"
				aria-selected={i === index}
				style:transform={item.transform}
				style:--size="{fontSize(entry.label)}px"
				style:--stretch={g.stretch}
				style:left={compact ? null : `${anchor}px`}
				style:max-width={compact ? null : `${room}px`}
				style:--room="{Math.max(0, room)}px"
				style:opacity={item.opacity.toFixed(3)}
				style:filter={item.blur < 0.05 ? null : `blur(${item.blur.toFixed(1)}px)`}
				style:z-index={10 - item.depth}
				onclick={() => onClick(i)}
				onkeydown={() => {}}
				oncontextmenu={(e) => {
					if (!onmenu) return;
					e.preventDefault();
					onmenu(e, entry);
				}}
				ondragover={(e) => ondragover?.(e, entry)}
				ondragleave={() => ondragleave?.(entry)}
				ondrop={(e) => ondrop?.(e, entry)}
				draggable={draggable?.(entry) ?? undefined}
				ondragstart={(e) => {
					// Carrying a song, not turning the drum.
					drag = null;
					ondragstart?.(e, entry);
				}}
				ondragend={() => ondragend?.()}
			>
				<span class="title">
					{entry.label}
				</span>
				{#if i === index}
					<!-- prettier-ignore -->
					<span class="caption"><span class="what">{caption(entry)}</span>{#if dense && onmenu}<button type="button" class="more" title="More" aria-label="More" onclick={(e) => { e.stopPropagation(); onmenu(e, entry); }}><Glyph name="dots" /></button>{/if}</span>
				{/if}
			</div>
		{/if}
	{/each}
</div>

<style>
	.drum {
		position: relative;
		width: 100%;
		height: 100%;
		perspective: 1000px;
		overflow: hidden;
		touch-action: none;
		user-select: none;
		outline: none;
	}
	.item {
		position: absolute;
		left: 24px;
		top: 50%;
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 6px;
		max-width: calc(100% - 32px);
		transform-origin: 0 50%;
		cursor: pointer;
		/* Focus is the listbox's (aria-activedescendant), shown by colour. A
		   clicked entry keeps the browser's focus, and its ring at the next
		   key press was a stray box round a word. */
		outline: none;
		/* Moved by the spring in the script, a frame at a time: no transition. */
		will-change: transform, opacity;
	}
	.compact .item {
		left: 50%;
		align-items: center;
		transform-origin: 50% 50%;
		translate: -50% 0;
	}
	.title {
		display: block;
		font-family: 'Sitka Subheading', 'Times New Roman', serif;
		font-weight: 400;
		letter-spacing: -0.06em;
		line-height: 0.8;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		max-width: 100%;
		font-size: var(--size);
		color: var(--music-dim);
		transform: scaleY(var(--stretch));
		transform-origin: 0 50%;
		padding: 0.12em 0.1em;
		border: 1px solid transparent;
		border-radius: 6px;
		transition: color 600ms cubic-bezier(0.4, 0, 0.2, 1), border-color 200ms ease;
	}
	.compact .title {
		transform-origin: 50% 50%;
	}
	.focused .title {
		color: var(--music-ink);
	}
	.drop .title {
		border-color: var(--music-ink);
	}
	.caption {
		/* Out of the flow, hung under the title (see the note at the top).
		   Clear the stretched title: it grows past its box by half the stretch.
		   Under the first letter, past the title's side padding. */
		position: absolute;
		top: 100%;
		left: 0;
		margin-top: calc(var(--size) * 0.8 * (var(--stretch) - 1) / 2 + 12px);
		margin-left: calc(var(--size) * 0.1);
		display: flex;
		align-items: center;
		gap: 8px;
		width: max-content;
		max-width: var(--room);
		font-family: var(--font-ui);
		font-size: 11px;
		letter-spacing: 0.14em;
		text-transform: uppercase;
		color: var(--music-faint);
		animation: caption-in 320ms 90ms ease-out both;
	}
	@keyframes caption-in {
		from {
			opacity: 0;
		}
	}
	.what {
		white-space: pre;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.more {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 28px;
		height: 28px;
		flex-shrink: 0;
		padding: 0;
		border: 0;
		border-radius: 6px;
		background: none;
		color: var(--music-faint);
		cursor: pointer;
		transition: color 150ms ease, background-color 150ms ease;
	}
	.more:hover,
	.more:focus-visible {
		color: var(--music-ink);
		background: var(--music-hover);
	}
	.compact .more {
		width: 44px;
		height: 44px;
	}
	.compact .caption {
		margin-left: 0;
		left: 50%;
		translate: -50% 0;
	}
	@media (prefers-reduced-motion: reduce) {
		.title {
			transition: none;
		}
		.caption {
			animation: none;
		}
	}
</style>
