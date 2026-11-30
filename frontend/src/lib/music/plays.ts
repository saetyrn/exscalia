// Listens on their way to the server's history (music_history.py), which the
// offline cache ranks by (MUSIC.md 6). One made without a connection waits
// here, with the time it started, and goes when the server answers again:
// songs played offline from the device's own copies count like any other.
import { ApiError } from '$lib/api';
import { readJson, writeJson } from './cache/store';

export type Listen = {
	song: string;
	device: string;
	seconds: number;
	duration: number | null;
	ended: 'finished' | 'skipped' | 'stopped';
	repeat: boolean;
	context: string | null;
	/** Epoch seconds when it started. */
	started: number;
};

const KEY = 'exscalia.music.plays.waiting';
/** A month of offline evenings is far under this. */
const MOST = 500;

const unreachable = (err: unknown) => err instanceof ApiError && err.status === 0;

export class Plays {
	#sending: Promise<void> | null = null;

	constructor(
		private send: (listen: Listen) => Promise<unknown>,
		private load: () => Listen[] = () => readJson<{ plays: Listen[] }>(KEY, { plays: [] }).plays,
		private save: (plays: Listen[]) => void = (plays) => writeJson(KEY, { plays })
	) {}

	get waiting(): number {
		return this.load().length;
	}

	/** Send one; kept for later if the server cannot be reached. */
	async report(listen: Listen) {
		try {
			await this.send(listen);
		} catch (err) {
			if (unreachable(err)) this.save([...this.load(), listen].slice(-MOST));
			return;
		}
		void this.flush();
	}

	/** Send what waited, oldest first, until one fails to reach the server. */
	flush(): Promise<void> {
		// Cleared in .finally, after the assignment: an empty queue finishes
		// without awaiting, and a reset inside would run before it.
		this.#sending ??= this.#drain().finally(() => (this.#sending = null));
		return this.#sending;
	}

	async #drain() {
		let waiting = this.load();
		while (waiting.length) {
			try {
				await this.send(waiting[0]);
			} catch (err) {
				if (unreachable(err)) return;
				// Refused (a song deleted meanwhile): it will never go.
			}
			waiting = this.load().slice(1);
			this.save(waiting);
		}
	}
}
