// What the Music page's drum holds at each level, and which stage object
// stands for each thing (MUSIC.md section 5). Pure functions over the
// library, so the rules are testable without a page.
//
// Top level: Liked, Playlists, Recent, then pinned folders (shortcuts, from
// any depth), then the top-level folders. Inside a folder: the folder's own
// songs as its first entry when it has any, then its subfolders. Inside
// Playlists: the playlists.
import type { StageObject } from './stage/objects';
import type { MusicFolder, MusicPlaylist, MusicSong } from './types';

export type EntryKind = 'liked' | 'playlists' | 'recent' | 'folder' | 'self' | 'playlist';

export interface Entry {
	key: string;
	kind: EntryKind;
	/** The folder or playlist; null for Liked, Playlists and Recent. */
	id: string | null;
	label: string;
	/** Songs it holds (folders: its own songs). */
	count: number;
	/** Enter goes a level deeper (a folder with subfolders, Playlists). */
	deeper: boolean;
}

export interface LibraryView {
	songs: Record<string, MusicSong>;
	folders: Record<string, MusicFolder>;
	playlists: Record<string, MusicPlaylist>;
	root: string[];
	liked: string[];
	playlistOrder: string[];
}

const live = (lib: LibraryView, ids: string[]) =>
	ids.filter((id) => lib.songs[id] && !lib.songs[id].trashed).length;

function folderEntry(lib: LibraryView, folder: MusicFolder, key = `folder:${folder.id}`): Entry {
	return {
		key,
		kind: 'folder',
		id: folder.id,
		label: folder.name,
		count: live(lib, folder.songs),
		deeper: folder.children.some((c) => lib.folders[c])
	};
}

export function rootEntries(lib: LibraryView): Entry[] {
	const out: Entry[] = [
		{ key: 'liked', kind: 'liked', id: null, label: 'Liked', count: live(lib, lib.liked), deeper: false },
		{ key: 'playlists', kind: 'playlists', id: null, label: 'Playlists', count: lib.playlistOrder.length, deeper: true },
		{ key: 'recent', kind: 'recent', id: null, label: 'Recent', count: 0, deeper: false }
	];
	const pinned = Object.values(lib.folders)
		.filter((f) => f.pinned)
		.sort((a, b) => a.name.localeCompare(b.name));
	for (const f of pinned) out.push(folderEntry(lib, f, `pin:${f.id}`));
	for (const id of lib.root) if (lib.folders[id]) out.push(folderEntry(lib, lib.folders[id]));
	return out;
}

export function folderEntries(lib: LibraryView, folderId: string): Entry[] {
	const folder = lib.folders[folderId];
	if (!folder) return [];
	const out: Entry[] = [];
	if (live(lib, folder.songs) || !folder.children.length) {
		out.push({ key: `self:${folder.id}`, kind: 'self', id: folder.id, label: folder.name, count: live(lib, folder.songs), deeper: false });
	}
	for (const id of folder.children) if (lib.folders[id]) out.push(folderEntry(lib, lib.folders[id]));
	return out;
}

export function playlistEntries(lib: LibraryView): Entry[] {
	return lib.playlistOrder
		.map((id) => lib.playlists[id])
		.filter((p): p is MusicPlaylist => !!p)
		.map((p) => ({ key: `playlist:${p.id}`, kind: 'playlist' as const, id: p.id, label: p.name, count: live(lib, p.songs), deeper: false }));
}

const fold = (s: string | null | undefined) => (s ?? '').normalize('NFKD').toLowerCase();

/** Folders and playlists whose name holds every word of the query. */
export function searchEntries(lib: LibraryView, query: string): Entry[] {
	const words = fold(query).split(/\s+/).filter(Boolean);
	if (!words.length) return [];
	const hit = (name: string) => words.every((w) => fold(name).includes(w));
	return [
		...Object.values(lib.folders).filter((f) => hit(f.name)).map((f) => folderEntry(lib, f, `found:${f.id}`)),
		...playlistEntries(lib).filter((e) => hit(e.label))
	];
}

/** Songs whose title, artist or album holds every word of the query. */
export function searchSongs(lib: LibraryView, query: string, limit = 200): MusicSong[] {
	const words = fold(query).split(/\s+/).filter(Boolean);
	if (!words.length) return [];
	const out: MusicSong[] = [];
	for (const song of Object.values(lib.songs)) {
		if (song.trashed) continue;
		const hay = fold(`${song.title} ${song.artist ?? ''} ${song.album ?? ''}`);
		if (words.every((w) => hay.includes(w))) out.push(song);
		if (out.length >= limit) break;
	}
	return out;
}

/** The folder a song is kept in: the one it plays from when that holds it,
 * else the first that does. Null for a song in no folder. */
export function songFolder(lib: LibraryView, songId: string, playingFrom: string | null = null): string | null {
	if (playingFrom && lib.folders[playingFrom]?.songs.includes(songId)) return playingFrom;
	return Object.values(lib.folders).find((f) => f.songs.includes(songId))?.id ?? null;
}

/** The folder's picked cover, or the cover all its songs share (MUSIC.md 3). */
export function folderCover(lib: LibraryView, folder: MusicFolder): string | null {
	return folder.cover ?? null;
}

/** The stage object for a drum entry. */
export function entryObject(lib: LibraryView, entry: Entry | undefined, coverUrl: (p: string | null) => string | null): StageObject {
	if (!entry) return { kind: 'blank' };
	switch (entry.kind) {
		case 'liked':
			return { kind: 'glass', shape: 'heart' };
		case 'playlists':
			return { kind: 'glass', shape: 'stack' };
		case 'recent':
			return { kind: 'glass', shape: 'clock' };
		case 'playlist': {
			const p = entry.id ? lib.playlists[entry.id] : undefined;
			return { kind: 'sleeve', cover: coverUrl(p?.cover ?? null) };
		}
		default: {
			const f = entry.id ? lib.folders[entry.id] : undefined;
			if (!f) return { kind: 'blank' };
			// A picked cover makes it a CD case; otherwise the 3D folder.
			if (f.cover) return { kind: 'case', cover: coverUrl(f.cover) };
			return { kind: 'folder', colour: f.colour ?? 'f59cb2', glyph: f.glyph, pinned: f.pinned };
		}
	}
}

/** The stage object for a song: a CD with its cover, or vinyl inside a
 * playlist. Inside a folder with a picked cover the song wears that cover
 * unless `own` asks for the song's own (clicking the disc switches). */
export function songObject(
	lib: LibraryView,
	song: MusicSong,
	context: { folder?: string | null; playlist?: boolean },
	own: boolean,
	coverUrl: (p: string | null) => string | null
): StageObject {
	const folder = context.folder ? lib.folders[context.folder] : undefined;
	const wearsFolder = !own && !!folder?.cover && folder.songs.includes(song.id);
	const cover = coverUrl(wearsFolder ? folder!.cover : song.cover);
	return context.playlist ? { kind: 'vinyl', cover } : { kind: 'cd', cover };
}

/** Whether clicking the disc has another cover to switch to. */
export function hasOtherCover(lib: LibraryView, song: MusicSong, folderId: string | null | undefined): boolean {
	const folder = folderId ? lib.folders[folderId] : undefined;
	return !!folder?.cover && !!song.cover && song.cover !== folder.cover && folder.songs.includes(song.id);
}
