// The Music page's 3D stage (MUSIC.md section 5): one floating object at a
// time over a soft floor shadow, lit by a photo studio. The objects are built
// in objects.ts, their materials in materials.ts.
//
// Motion, the owner's spec: idle, a disc bobs gently and turns slowly at a
// constant rate about its vertical axis, so its rainbow back shows; other
// objects bob and sway about 25 degrees. Play turns the disc to face front
// and settles the bob (about 0.8 s), then spins it about its hole up to one
// turn every 12 s. Pause freezes it where it is; after 5 s still paused it
// eases back into the idle bob and turn. Reduced motion holds everything still.
//
// Changing object, the owner's ask (Nov 29): the old one leaves and the new
// one arrives the way the drum's words moved. Turning to the next entry, the
// words go up, so the old object rises out shrinking and turning away while
// the new one rises in from below and settles with a slight overshoot; back
// the other way, the reverse. A change the drum did not make (a song, a
// folder entered) grows the new one in place. Reduced motion swaps at once.
//
// How that is drawn (reworked Nov 29, the owner found it jittery and plain):
// nothing appears or vanishes at a size you can see. The old object gathers
// speed as it goes, turning away, and is down to nothing as it gets there;
// the new one starts from nothing, comes in turned and unwinds as it settles
// a touch past its size and back. Changed in place, the new one waits a
// moment for the old one to clear, so the two never sit inside each other.
// The floor shadow passes from one to the other without going out. A stalled
// frame counts as a twentieth of a second at most, so a stall delays the
// movement and does not skip it.
//
// The light inside the crystal icons runs on its own clock (materials.ts
// prismTime), advanced here; it too holds still under reduced motion. They
// throw no rainbow on the floor: the owner had it taken out (Nov 29).
import * as THREE from 'three';
import { contactShadow, LIGHT_DIRECTIONS, prismBackdrop, prismTime, studioEnvironment } from './materials';
import { build, disposeShared, objectFamily, objectKey, type Built, type StageObject, type TextureLoader } from './objects';

export { objectKey, type StageObject, type TextureLoader } from './objects';

const TAU = Math.PI * 2;
const BOB_HEIGHT = 0.07;
const BOB_PERIOD = 3; // seconds, up and down
const IDLE_TURN = TAU / 10; // one turn every 10 s
const PLAY_SPIN = TAU / 12; // saetyrn.com's disc: one turn every 12 s
const SWAY = 0.44; // about 25 degrees
const SWAY_PERIOD = 9;
const RESUME_AFTER = 5; // seconds paused before the idle motion comes back
const FLOOR = -1.42;
const CAMERA_DISTANCE = 7.4;
const LEAVE = 0.36; // seconds for the old object to go
const ARRIVE = 0.72; // and for the new one to settle
const TRAVEL = 1.5; // how far they travel up or down, in scene units
const WAIT = 0.05; // the new one sets off this long after the old one
const WAIT_IN_PLACE = 0.17; // longer where they would share the spot
const UNWIND = 0.75; // radians it comes in turned by
const MAX_FRAME = 0.05; // seconds one frame may count for
// Canvas pixels per CSS pixel, at most. Pure crystal (objects.ts `soft`) has
// no print or edge a finer grid would show, and its shader is the dearest
// on the stage: at 1.5 it draws 44% fewer pixels, which is what brings the
// stack of three up to the display's rate on an M4 (47 to 59 a second).
const SHARP = 2;
const SOFT = 1.5;
// The key light, for everything but crystal: the studio map alone lights a
// surface evenly from all round, which is flat. A lamp where the key softbox
// hangs gives printed and moulded things a lit side, a highlight that travels
// as they turn, and the shadows their parts throw on each other. The map is
// turned down by what the lamp adds, so covers keep their printed colours.
const KEY_LIGHT = 1.5;
const KEY_ENVIRONMENT = 0.78;

/** Exponential approach: `rate` per second, frame-rate independent. */
function approach(current: number, target: number, rate: number, dt: number): number {
	return target + (current - target) * Math.exp(-rate * dt);
}

type Phase = 'idle' | 'align' | 'spinning' | 'frozen' | 'resuming';

interface Live {
	key: string;
	family: string;
	built: Built;
	phase: Phase;
	bobPhase: number;
	bobRate: number;
	bobAmp: number;
	yaw: number;
	turnSpeed: number;
	swayPhase: number;
	swayRate: number;
	spinAngle: number;
	spinSpeed: number;
	alignTo: number;
	frozenAt: number;
	enter: number;
	/** The way it came in: 1 from below (the drum turned on), -1 from above, 0 in place. */
	from: number;
}

interface Leaving {
	live: Live;
	t: number;
	/** The way it goes: 1 up, -1 down, 0 in place. */
	to: number;
	scale: number;
	y: number;
	yaw: number;
}

/** Ease out with a slight overshoot, for an object settling into place:
 * 0 at 0, about 1.05 at its most, 1 at 1. */
function settle(k: number): number {
	const c = 1.2;
	return 1 + (c + 1) * Math.pow(k - 1, 3) + c * Math.pow(k - 1, 2);
}

/** A scale of exactly nothing makes a matrix three cannot invert. */
const SMALLEST = 0.001;

export interface StageOptions {
	reducedMotion: boolean;
	/** The page colour behind the canvas, which glass refracts. */
	backdrop: string;
}

export class StageScene {
	readonly renderer: THREE.WebGLRenderer;
	readonly scene = new THREE.Scene();
	readonly camera = new THREE.PerspectiveCamera(28, 1, 0.1, 60);
	#env: THREE.Texture;
	#shadow: THREE.Mesh;
	#shadowTexture: THREE.Texture;
	#backdrop: THREE.Mesh;
	#key: THREE.DirectionalLight;
	#live: Live | null = null;
	#leaving: Leaving[] = [];
	#playing = false;
	#wanted: string | null = null;
	#clock = new THREE.Clock();
	#reduced: boolean;
	#load: TextureLoader;
	#textures = new Map<string, Promise<THREE.Texture | null>>();
	// One object of each family shown, kept off the stage when it leaves. A
	// shader program lives only as long as a material that uses it, and
	// compiling one blocks the page: disposing every object as it left had
	// each change of kind compile its eight or nine programs again, which
	// stuttered the drum's turn. Coming back to the very object kept, it is
	// put back as it is.
	#kept = new Map<string, { key: string; built: Built }>();

	constructor(canvas: HTMLCanvasElement, load: TextureLoader, options: StageOptions) {
		this.renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: 'high-performance' });
		this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, SHARP));
		this.renderer.outputColorSpace = THREE.SRGBColorSpace;
		// Khronos PBR Neutral: made for product renders, it keeps whites white
		// and printed colours true, where AgX greyed glass and covers.
		this.renderer.toneMapping = THREE.NeutralToneMapping;
		this.renderer.toneMappingExposure = 1;
		this.renderer.setClearColor(0x000000, 0);
		// Glass refracts what was drawn behind it in a separate pass. On a
		// see-through canvas that is nothing at all (alpha 0), which three
		// turns into blown-out white. This wall, in the page's colour, is
		// painted only in that pass: in the visible one it writes no colour.
		this.#backdrop = new THREE.Mesh(
			new THREE.PlaneGeometry(80, 80),
			new THREE.MeshBasicMaterial({ color: 0xffffff, depthWrite: false, toneMapped: false })
		);
		this.#backdrop.position.z = -8;
		this.#backdrop.renderOrder = -1;
		this.#backdrop.onBeforeRender = (renderer) => {
			(this.#backdrop.material as THREE.MeshBasicMaterial).colorWrite = renderer.getRenderTarget() !== null;
		};
		this.scene.add(this.#backdrop);
		this.setBackdrop(options.backdrop);
		this.#env = studioEnvironment(this.renderer);
		this.scene.environment = this.#env;
		this.scene.environmentIntensity = 1;

		// One shadow map, the stage's one extra pass. Crystal neither casts
		// nor takes it (objects.ts), and the lamp is dark for crystal.
		this.renderer.shadowMap.enabled = true;
		this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
		this.#key = new THREE.DirectionalLight(0xffffff, 0);
		this.#key.position.copy(LIGHT_DIRECTIONS[0]).multiplyScalar(9);
		this.#key.castShadow = true;
		this.#key.shadow.mapSize.set(1024, 1024);
		const lit = this.#key.shadow.camera;
		lit.left = lit.bottom = -1.9;
		lit.right = lit.top = 1.9;
		lit.near = 5;
		lit.far = 13;
		this.#key.shadow.bias = -0.0006;
		this.#key.shadow.normalBias = 0.012;
		this.#key.shadow.radius = 3;
		this.scene.add(this.#key);

		this.#shadowTexture = contactShadow();
		this.#shadow = new THREE.Mesh(
			new THREE.PlaneGeometry(3.4, 3.4),
			new THREE.MeshBasicMaterial({ map: this.#shadowTexture, transparent: true, depthWrite: false, toneMapped: false })
		);
		this.#shadow.rotation.x = -Math.PI / 2;
		this.#shadow.position.y = FLOOR;
		this.scene.add(this.#shadow);

		this.camera.position.set(0, 1.05, CAMERA_DISTANCE);
		this.camera.lookAt(0, -0.12, 0);
		this.#reduced = options.reducedMotion;
		this.#load = (url) => {
			let pending = this.#textures.get(url);
			if (!pending) {
				pending = load(url);
				this.#textures.set(url, pending);
			}
			return pending;
		};
	}

	/** Glass refracts what is behind it; the canvas is see-through, so the
	 * refraction pass is shown the page's colour instead. */
	setBackdrop(colour: string) {
		(this.#backdrop.material as THREE.MeshBasicMaterial).color.set(colour);
		prismBackdrop.value.set(colour);
	}

	resize(width: number, height: number) {
		if (!width || !height) return;
		this.renderer.setSize(width, height, false);
		this.camera.aspect = width / height;
		// Keep the object the same size in a narrow box as in a wide one.
		const distance = width < height ? CAMERA_DISTANCE * (height / width) * 0.82 : CAMERA_DISTANCE;
		this.camera.position.set(0, 1.05 * (distance / CAMERA_DISTANCE), distance);
		this.camera.lookAt(0, -0.12, 0);
		this.camera.updateProjectionMatrix();
	}

	setReducedMotion(reduced: boolean) {
		this.#reduced = reduced;
	}

	/** Show this object. The same object again keeps its motion going.
	 * `direction`: 1 the drum turned to the next entry, -1 back, 0 neither.
	 * `subject`: what the object stands for (a song, a folder). Two songs
	 * with one cover build the same object; a new subject still makes the
	 * change, so the stage moves with the drum and does not sit still. */
	async show(o: StageObject, direction = 0, subject = '') {
		const key = `${objectKey(o)}|${subject}`;
		this.#wanted = key;
		if (this.#live?.key === key) return;
		const family = objectFamily(o);
		const kept = this.#kept.get(family);
		let built: Built;
		if (kept?.key === key) {
			this.#kept.delete(family);
			built = kept.built;
			built.group.visible = true;
		} else {
			built = await build(o, this.#load);
			// A kind not seen yet: let its programs compile off the main thread
			// where the browser can, before it is drawn.
			if (this.#wanted === key) await this.renderer.compileAsync(built.group, this.camera, this.scene).catch(() => {});
			if (this.#wanted !== key || this.#live?.key === key) {
				built.dispose();
				return;
			}
		}
		const to = Math.sign(direction);
		const old = this.#live;
		if (old) {
			const g = old.built.group;
			if (this.#reduced) {
				this.#retire(old);
			} else this.#leaving.push({ live: old, t: 0, to, scale: g.scale.x, y: g.position.y, yaw: g.rotation.y });
		}
		this.#live = {
			key,
			family,
			built,
			phase: 'idle',
			bobPhase: Math.random() * TAU,
			bobRate: 1,
			bobAmp: 1,
			yaw: built.turns ? -0.6 : 0,
			turnSpeed: IDLE_TURN,
			swayPhase: 0,
			swayRate: 1,
			spinAngle: 0,
			spinSpeed: 0,
			alignTo: 0,
			frozenAt: 0,
			// Below nothing while it waits its turn.
			enter: this.#reduced ? 1 : old ? -(to ? WAIT : WAIT_IN_PLACE) / ARRIVE : 0,
			from: to
		};
		this.scene.add(built.group);
		const density = Math.min(window.devicePixelRatio || 1, built.soft ? SOFT : SHARP);
		if (density !== this.renderer.getPixelRatio()) this.renderer.setPixelRatio(density);
		if (this.#playing && built.spin) this.#play(this.#live, true);
	}

	/** Take an object off the stage and keep it for its family, in place of
	 * the one kept before. */
	#retire(live: Live) {
		this.scene.remove(live.built.group);
		const before = this.#kept.get(live.family);
		if (before && before.built !== live.built) before.built.dispose();
		this.#kept.set(live.family, { key: live.key, built: live.built });
	}

	setPlaying(playing: boolean) {
		if (playing === this.#playing) return;
		this.#playing = playing;
		const live = this.#live;
		if (!live?.built.spin) return;
		if (playing) this.#play(live, false);
		else {
			// Freeze where it is; idle comes back after RESUME_AFTER.
			live.phase = 'frozen';
			live.frozenAt = this.#clock.elapsedTime;
			live.bobRate = 0;
			live.turnSpeed = 0;
			live.spinSpeed = 0;
		}
	}

	#play(live: Live, instantly: boolean) {
		live.phase = 'align';
		// The next front-facing angle ahead, so it keeps turning the same way.
		live.alignTo = Math.ceil(live.yaw / TAU) * TAU;
		if (instantly) {
			live.yaw = live.alignTo;
			live.bobAmp = 0;
			live.phase = 'spinning';
		}
	}

	/** Advance and draw one frame. */
	frame() {
		const dt = Math.min(this.#clock.getDelta(), MAX_FRAME);
		const now = this.#clock.elapsedTime;
		const live = this.#live;
		// The light in the crystals plays on; reduced motion holds it.
		if (!this.#reduced) prismTime.value += dt;
		if (live) this.#move(live, dt, now);
		// Crystal is lit by the studio alone, as it was made to be.
		const crystal = !live || live.built.prism;
		this.#key.intensity = approach(this.#key.intensity, crystal ? 0 : KEY_LIGHT, 14, dt);
		this.scene.environmentIntensity = approach(this.scene.environmentIntensity, crystal ? 1 : KEY_ENVIRONMENT, 14, dt);
		for (const leaving of this.#leaving) {
			leaving.t += dt;
			const k = Math.min(1, leaving.t / LEAVE);
			const g = leaving.live.built.group;
			// It holds its size as it sets off and is gone as it arrives.
			g.scale.setScalar(Math.max(SMALLEST, leaving.scale * (1 - k * k * k)));
			g.position.y = leaving.y + leaving.to * TRAVEL * k * k;
			g.rotation.y = leaving.yaw + (leaving.to || 1) * k * k * 1.2;
			g.visible = k < 1;
		}
		this.#leaving = this.#leaving.filter((leaving) => {
			if (leaving.t < LEAVE) return true;
			this.#retire(leaving.live);
			return false;
		});
		this.renderer.render(this.scene, this.camera);
	}

	#move(live: Live, dt: number, now: number) {
		const g = live.built.group;
		live.enter = Math.min(1, live.enter + dt / ARRIVE);
		const enter = Math.max(0, live.enter);
		// The shadow comes with it; the size settles past 1.
		const e = 1 - Math.pow(1 - enter, 3);
		g.scale.setScalar(Math.max(SMALLEST, settle(enter)));
		g.visible = live.enter > 0;
		const arriving = -live.from * TRAVEL * (1 - e);
		// It comes in turned the way it travels and unwinds as it settles.
		const unwind = -(live.from || 1) * UNWIND * Math.pow(1 - enter, 3);
		const shadow = this.#shadow.material as THREE.MeshBasicMaterial;
		// The one leaving keeps the shadow until this one has it.
		let present = e;
		for (const leaving of this.#leaving) present = Math.max(present, 1 - leaving.t / LEAVE);
		if (this.#reduced) {
			g.position.y = 0;
			g.rotation.set(0, 0, 0);
			if (live.built.spin) live.built.spin.rotation.z = 0;
			shadow.opacity = live.built.shadow * e;
			return;
		}

		const disc = !!live.built.spin;
		switch (live.phase) {
			case 'idle':
				live.bobRate = approach(live.bobRate, 1, 4, dt);
				live.bobAmp = approach(live.bobAmp, 1, 4, dt);
				live.turnSpeed = approach(live.turnSpeed, IDLE_TURN, 4, dt);
				live.swayRate = approach(live.swayRate, 1, 4, dt);
				break;
			case 'align':
				live.bobAmp = approach(live.bobAmp, 0, 6, dt);
				live.yaw = approach(live.yaw, live.alignTo, 6, dt);
				live.turnSpeed = 0;
				if (Math.abs(live.yaw - live.alignTo) < 0.01 && live.bobAmp < 0.02) {
					live.yaw = live.alignTo;
					live.phase = 'spinning';
				}
				break;
			case 'spinning':
				live.bobAmp = approach(live.bobAmp, 0, 6, dt);
				live.spinSpeed = approach(live.spinSpeed, PLAY_SPIN, 3, dt);
				break;
			case 'frozen':
				if (now - live.frozenAt >= RESUME_AFTER) live.phase = 'resuming';
				break;
			case 'resuming':
				live.bobRate = approach(live.bobRate, 1, 1.6, dt);
				live.turnSpeed = approach(live.turnSpeed, IDLE_TURN, 1.6, dt);
				live.swayRate = approach(live.swayRate, 1, 1.6, dt);
				live.bobAmp = approach(live.bobAmp, 1, 1.6, dt);
				if (live.turnSpeed > IDLE_TURN * 0.98) live.phase = 'idle';
				break;
		}

		live.bobPhase += dt * (TAU / BOB_PERIOD) * live.bobRate;
		const lift = Math.sin(live.bobPhase) * BOB_HEIGHT * live.bobAmp;
		g.position.y = lift + arriving;
		if (disc) {
			live.yaw += live.turnSpeed * dt;
			live.spinAngle -= live.spinSpeed * dt;
			g.rotation.set(0.1 * live.bobAmp, live.yaw + unwind, 0);
			live.built.spin!.rotation.z = live.spinAngle;
		} else {
			live.swayPhase += dt * (TAU / SWAY_PERIOD) * live.swayRate;
			live.yaw = Math.sin(live.swayPhase) * SWAY;
			g.rotation.set(0.08 + Math.sin(live.bobPhase * 0.5) * 0.03, live.yaw + unwind, 0);
		}
		// The shadow softens and spreads as the object rises.
		const height = (lift / BOB_HEIGHT + 1) / 2;
		shadow.opacity = approach(shadow.opacity, live.built.shadow * present * (0.85 - height * 0.25), 16, dt);
		this.#shadow.scale.setScalar(0.92 + height * 0.12);
	}

	dispose() {
		this.#live?.built.dispose();
		for (const leaving of this.#leaving) leaving.live.built.dispose();
		for (const kept of this.#kept.values()) kept.built.dispose();
		disposeShared();
		for (const pending of this.#textures.values()) void pending.then((t) => t?.dispose());
		this.#shadow.geometry.dispose();
		(this.#shadow.material as THREE.Material).dispose();
		this.#shadowTexture.dispose();
		this.#key.dispose();
		this.#backdrop.geometry.dispose();
		(this.#backdrop.material as THREE.Material).dispose();
		this.#env.dispose();
		this.renderer.dispose();
	}
}
