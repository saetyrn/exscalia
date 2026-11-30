import { describe, expect, it } from 'vitest';
import { entryObject, folderEntries, hasOtherCover, rootEntries, searchEntries, searchSongs, songFolder, songObject, type LibraryView } from './entries';
import type { MusicFolder, MusicSong } from './types';

const song = (id: string, extra: Partial<MusicSong> = {}): MusicSong => ({
	id, file: `${id}.mp3`, bytes: 1, mime: 'audio/mpeg', title: id.toUpperCase(), artist: 'Lil Uzi Vert',
	album: null, year: null, genre: null, track: null, disc: null, duration: 60, cover: null,
	liked: false, added: '2026-11-28T00:00:00Z', missing: false, ...extra
});
const folder = (id: string, extra: Partial<MusicFolder> = {}): MusicFolder => ({
	id, name: id, children: [], songs: [], liked: [], cover: null, colour: 'f59cb2', glyph: null, pinned: false, ...extra
});
const url = (p: string | null) => (p ? `/api/${p}` : null);

function lib(): LibraryView {
	return {
		songs: { a: song('a', { cover: 'attachments/a.png' }), b: song('b'), c: song('c', { trashed: { at: 'x', folders: [] } }) },
		folders: {
			rap: folder('rap', { name: 'Rap', children: ['uzi'], songs: ['a', 'c'] }),
			uzi: folder('uzi', { name: 'Uzi', songs: ['b'], cover: 'attachments/case.png', pinned: true }),
			empty: folder('empty', { name: 'Empty' })
		},
		playlists: { p: { id: 'p', name: 'Night drive', songs: ['a'], cover: null, background: null, blur: 24, dim: 45 } },
		root: ['rap', 'empty'],
		liked: ['a'],
		playlistOrder: ['p']
	};
}

describe('music drum entries', () => {
	it('puts Liked, Playlists, Recent, pins, then folders at the top', () => {
		const keys = rootEntries(lib()).map((e) => e.key);
		expect(keys).toEqual(['liked', 'playlists', 'recent', 'pin:uzi', 'folder:rap', 'folder:empty']);
		const rap = rootEntries(lib()).find((e) => e.key === 'folder:rap')!;
		expect(rap.deeper).toBe(true);
		expect(rap.count).toBe(1); // the trashed song does not count
	});

	it('shows a folder\'s own songs first, then its subfolders', () => {
		expect(folderEntries(lib(), 'rap').map((e) => e.key)).toEqual(['self:rap', 'folder:uzi']);
		// A folder with nothing in it still has its own entry, so it is not blank.
		expect(folderEntries(lib(), 'empty').map((e) => e.key)).toEqual(['self:empty']);
	});

	it('searches folders, playlists and songs by every word', () => {
		expect(searchEntries(lib(), 'nig').map((e) => e.label)).toEqual(['Night drive']);
		expect(searchSongs(lib(), 'uzi vert').map((s) => s.id).sort()).toEqual(['a', 'b']);
		expect(searchSongs(lib(), '   ')).toEqual([]);
	});

	it('picks the stage object for each entry', () => {
		const L = lib();
		const at = (key: string) => rootEntries(L).find((e) => e.key === key);
		expect(entryObject(L, at('liked'), url)).toEqual({ kind: 'glass', shape: 'heart' });
		expect(entryObject(L, at('recent'), url)).toEqual({ kind: 'glass', shape: 'clock' });
		expect(entryObject(L, at('pin:uzi'), url)).toEqual({ kind: 'case', cover: '/api/attachments/case.png' });
		expect(entryObject(L, at('folder:rap'), url)).toMatchObject({ kind: 'folder', colour: 'f59cb2' });
		expect(entryObject(L, undefined, url)).toEqual({ kind: 'blank' });
	});

	it('a song wears its folder\'s picked cover inside it, its own elsewhere', () => {
		const L = lib();
		L.folders.uzi.songs = ['a', 'b'];
		expect(songObject(L, L.songs.a, { folder: 'uzi' }, false, url)).toEqual({ kind: 'cd', cover: '/api/attachments/case.png' });
		expect(songObject(L, L.songs.a, { folder: 'uzi' }, true, url)).toEqual({ kind: 'cd', cover: '/api/attachments/a.png' });
		expect(songObject(L, L.songs.a, { folder: null, playlist: true }, false, url)).toEqual({ kind: 'vinyl', cover: '/api/attachments/a.png' });
		expect(hasOtherCover(L, L.songs.a, 'uzi')).toBe(true);
		expect(hasOtherCover(L, L.songs.b, 'uzi')).toBe(false);
	});

	it('finds the folder a song is kept in', () => {
		const l = lib();
		l.folders.empty.songs = ['a'];
		expect(songFolder(l, 'a')).toBe('rap');
		expect(songFolder(l, 'a', 'empty')).toBe('empty');
		// Played from a folder that does not hold it (or from none).
		expect(songFolder(l, 'b', 'rap')).toBe('uzi');
		expect(songFolder(l, 'nowhere')).toBeNull();
	});
});
