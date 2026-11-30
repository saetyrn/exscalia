<!--
	Music (MUSIC.md section 5): the 3D stage on the left, the saetyrn.com drum
	in the middle, the focused entry's songs on the right.

	Where you are rides in the query (?folder=, ?view=playlists | trash), so
	moving around never remounts the page; which entry the drum has in focus
	is remembered per level for the visit.

	Keys: Up and Down turn the drum (or move in the list); Right or Enter goes
	deeper or into the list; Left, Escape and Backspace come back; Enter on a
	song plays from it; Space plays and pauses; typing opens the search.

	The behaviour of the list (the liked part above a divider, numbers,
	dragging, menus, uploads, playlists, trash) is Deploy 2's.
-->
<script lang="ts" module>
	// Which entry each level last had in focus, for this visit.
	const remembered = new Map<string, number>();
</script>

<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { cubicIn, cubicOut } from 'svelte/easing';
	import type { TransitionConfig } from 'svelte/transition';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import Glyph from '$lib/Glyph.svelte';
	import MediaChatPopover from '$lib/MediaChatPopover.svelte';
	import { omniaContext } from '$lib/stores.svelte';
	import { confirmDialog, notify, promptDialog } from '$lib/ui.svelte';
	import { musicApi, sessionApi } from '$lib/music/api';
	import { jump } from '$lib/music/jump';
	import Drum from '$lib/music/Drum.svelte';
	import EditDialog from '$lib/music/EditDialog.svelte';
	import {
		entryObject,
		folderEntries,
		hasOtherCover,
		playlistEntries,
		rootEntries,
		searchEntries,
		searchSongs,
		songObject,
		type Entry
	} from '$lib/music/entries';
	import { coverIn, coverUrl, downloadUrl, formatTime, library } from '$lib/music/library.svelte';
	import Menu, { type MenuItem } from '$lib/music/Menu.svelte';
	import Picker from '$lib/music/Picker.svelte';
	import { player } from '$lib/music/player.svelte';
	import Stage from '$lib/music/stage/Stage.svelte';
	import type { StageObject } from '$lib/music/stage/objects';
	import { filesFromDrop, filesFromInput, formatBytes, uploads } from '$lib/music/uploads.svelte';
	import type { MusicFolder, MusicPlaylist, MusicSong } from '$lib/music/types';

	type Context =
		| { type: 'regular'; folder: string }
		| { type: 'folder-liked'; folder: string }
		| { type: 'liked' }
		| { type: 'playlist'; playlist: string }
		| { type: 'recent' }
		| { type: 'search' }
		| { type: 'trash' };

	type Dragging =
		| { kind: 'song'; id: string; ctx: Context }
		| { kind: 'playlist'; id: string };

	const DRAG_TYPE = 'application/x-exscalia-music';

	let root: HTMLDivElement | undefined = $state();
	let dark = $state(false);
	// Phones get the drum's centred column (lib/recipes/carousel.ts compact).
	let compact = $state(false);

	onMount(() => {
		void library.ensure();
		// The saetyrn.com look follows the app theme: its dark palette under a
		// dark background, its light one otherwise.
		const probe = document.createElement('span');
		probe.style.color = 'var(--bg)';
		probe.style.display = 'none';
		document.body.append(probe);
		const measure = () => {
			const [r, g, b] = (getComputedStyle(probe).color.match(/\d+(\.\d+)?/g) ?? ['255', '255', '255']).map(Number);
			dark = 0.2126 * r + 0.7152 * g + 0.0722 * b < 110;
		};
		measure();
		const watch = new MutationObserver(measure);
		watch.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'style', 'class'] });
		const scheme = window.matchMedia('(prefers-color-scheme: dark)');
		scheme.addEventListener('change', measure);
		const phone = window.matchMedia('(max-width: 760px)');
		const fit = () => (compact = phone.matches);
		fit();
		phone.addEventListener('change', fit);
		return () => {
			watch.disconnect();
			scheme.removeEventListener('change', measure);
			phone.removeEventListener('change', fit);
			probe.remove();
		};
	});

	// -- where we are -------------------------------------------------------------

	const params = $derived(page.url.searchParams);
	const folderId = $derived(params.get('folder'));
	const view = $derived(folderId ? 'folder' : (params.get('view') ?? 'root'));
	const trail = $derived(library.trail(folderId));

	let query = $state('');
	let searching = $state(false);
	let searchInput: HTMLInputElement | undefined = $state();

	const levelKey = $derived(searching ? `search:${query}` : view === 'folder' ? `folder:${folderId}` : view);
	const entries = $derived.by((): Entry[] => {
		if (searching) return searchEntries(library, query);
		if (view === 'playlists') return playlistEntries(library);
		if (view === 'folder' && folderId) return folderEntries(library, folderId);
		if (view === 'trash') return [];
		return rootEntries(library);
	});

	let drumIndex = $state(0);
	let omniaOpen = $state(false);
	let mode = $state<'drum' | 'list'>('drum');
	let listIndex = $state(0);

	// Each level comes back to the entry it last had in focus. Before the
	// page is drawn, so the level's drum arrives already there and the stage
	// (below) sees a change of level, not a turn.
	let lastLevel = '';
	$effect.pre(() => {
		const key = levelKey;
		if (key === lastLevel) return;
		lastLevel = key;
		drumIndex = remembered.get(key) ?? 0;
		mode = searching ? mode : 'drum';
		listIndex = 0;
	});
	$effect(() => {
		remembered.set(levelKey, drumIndex);
	});

	const focused = $derived(entries[drumIndex] as Entry | undefined);

	// Which way the drum last turned, and when, so the stage's objects travel
	// with its words (scene.ts). A level change is neither way.
	let stageTurn = $state({ direction: 0, at: 0 });
	let lastTurn = { level: '', index: 0 };
	$effect.pre(() => {
		// Among an entry's songs it is their drum that turns.
		const turn = { level: `${levelKey}|${mode}`, index: mode === 'list' ? listIndex : drumIndex };
		const direction = turn.level === lastTurn.level ? Math.sign(turn.index - lastTurn.index) : 0;
		lastTurn = turn;
		stageTurn = { direction, at: performance.now() };
	});
	const pick = (ids: string[]) => ids.map((id) => library.songs[id]).filter((s): s is MusicSong => !!s && !s.trashed);
	const listFolder = $derived(
		focused && (focused.kind === 'folder' || focused.kind === 'self') && focused.id ? library.folders[focused.id] : undefined
	);
	const listPlaylist = $derived(focused?.kind === 'playlist' && focused.id ? library.playlists[focused.id] : undefined);
	const playlists = $derived(
		library.playlistOrder.map((id) => library.playlists[id]).filter((p): p is MusicPlaylist => !!p)
	);

	// What OMNIA is told the user is looking at, so "this folder" and "song
	// 4" need no lookup. The layout sets it per pathname; moving around here
	// is only a query change.
	$effect(() => {
		const path = (id: string) =>
			library
				.trail(id)
				.map((f) => f.name)
				.join(' / ');
		const where = searching
			? `searching "${query}"`
			: view === 'folder' && folderId
				? `in the folder ${path(folderId)}`
				: view === 'playlists'
					? 'in Playlists'
					: view === 'trash'
						? 'in the Music trash'
						: 'at the top';
		const shown = listFolder
			? `the folder ${path(listFolder.id)} (id ${listFolder.id})`
			: listPlaylist
				? `the playlist "${listPlaylist.name}" (id ${listPlaylist.id})`
				: (focused?.label ?? '');
		omniaContext.view = `Music, ${where}${shown ? `; the song list shows ${shown}` : ''}`;
	});

	// -- Recent: played and added ---------------------------------------------------

	let recentKind = $state<'played' | 'added'>('played');
	let played = $state<string[]>([]);
	$effect(() => {
		if (focused?.kind !== 'recent') return;
		void library.revision;
		void player.version;
		sessionApi
			.recent(100)
			.then((r) => (played = r.played.map((p) => p.song)))
			.catch(() => {});
	});
	const added = $derived(
		Object.values(library.songs)
			.filter((s) => !s.trashed)
			.sort((a, b) => b.added.localeCompare(a.added))
			.slice(0, 100)
	);

	// -- the list on the right ------------------------------------------------------

	interface Row {
		song: MusicSong;
		ctx: Context;
		number: string;
		/** In a folder's liked part: the song's number below the divider. */
		regularNumber: number | null;
	}

	const rows = $derived.by((): { liked: Row[]; main: Row[] } => {
		const numbered = (songs: MusicSong[], ctx: Context): Row[] =>
			songs.map((song, i) => ({ song, ctx, number: String(i + 1).padStart(2, '0'), regularNumber: null }));
		if (view === 'trash') return { liked: [], main: library.trashed.map((song) => ({ song, ctx: { type: 'trash' }, number: '', regularNumber: null })) };
		if (searching && query.trim()) return { liked: [], main: numbered(searchSongs(library, query), { type: 'search' }) };
		if (listFolder) {
			const f = listFolder;
			return {
				liked: pick(f.liked).map((song) => ({
					song,
					ctx: { type: 'folder-liked', folder: f.id },
					number: '',
					regularNumber: f.songs.indexOf(song.id) + 1
				})),
				main: numbered(pick(f.songs), { type: 'regular', folder: f.id })
			};
		}
		if (focused?.kind === 'liked') return { liked: [], main: numbered(pick(library.liked), { type: 'liked' }) };
		if (listPlaylist) return { liked: [], main: numbered(pick(listPlaylist.songs), { type: 'playlist', playlist: listPlaylist.id }) };
		if (focused?.kind === 'recent')
			return { liked: [], main: numbered(recentKind === 'played' ? pick(played) : added, { type: 'recent' }) };
		return { liked: [], main: [] };
	});
	const listRows = $derived([...rows.liked, ...rows.main]);
	// An opened entry's songs, or a search that found songs and no folders:
	// shown as a dense drum in the drum's place (the owner, Nov 29).
	const listing = $derived(mode === 'list' || (searching && !entries.length && listRows.length > 0));
	type SongItem = { key: string; label: string; row: Row };
	const songItems = $derived(listRows.map((row): SongItem => ({ key: `${row.ctx.type}:${row.song.id}`, label: row.song.title, row })));

	// A change of level, or into and out of an entry's songs, swaps the whole
	// drum: the old words leave the way you came and the new ones come in
	// from where you are going (deeper from the right, back from the left).
	// Typing in the search is one level, not one per letter.
	const swapKey = $derived(searching ? 'search' : `${levelKey}${listing ? '|songs' : ''}`);
	let swapWay = 0;
	let lastSwap = { key: '', depth: 0 };
	$effect.pre(() => {
		// (`depth`, further down, is not made yet when this first runs.)
		const deep = view === 'folder' ? trail.length + 1 : view === 'root' ? 1 : 2;
		const now = { key: swapKey, depth: searching ? 0 : deep + (listing ? 1 : 0) };
		if (now.key === lastSwap.key) return;
		swapWay = lastSwap.key ? Math.sign(now.depth - lastSwap.depth) : 0;
		lastSwap = now;
	});
	const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
	function levelIn(_node: Element): TransitionConfig {
		const way = swapWay;
		return {
			delay: calm() ? 0 : 110,
			duration: calm() ? 0 : 440,
			easing: cubicOut,
			css: (t) => `opacity: ${t}; transform: translate3d(${((1 - t) * way * 64).toFixed(2)}px, 0, 0)`
		};
	}
	function levelOut(_node: Element): TransitionConfig {
		const way = swapWay;
		return {
			duration: calm() ? 0 : 190,
			easing: cubicIn,
			css: (t) => `opacity: ${t}; transform: translate3d(${((t - 1) * way * 48).toFixed(2)}px, 0, 0)`
		};
	}

	// -- the stage ------------------------------------------------------------------

	let hovered = $state<{ song: MusicSong; ctx: Context } | null>(null);
	let ownCover = $state<Record<string, boolean>>({});
	const ctxFolder = (ctx: Context) => (ctx.type === 'regular' || ctx.type === 'folder-liked' ? ctx.folder : null);
	const keyboardRow = $derived(listing ? listRows[listIndex] : undefined);
	const shownSong = $derived.by((): { song: MusicSong; folder: string | null; playlist: boolean } | null => {
		const from = hovered ?? (keyboardRow ? { song: keyboardRow.song, ctx: keyboardRow.ctx } : null);
		if (from) return { song: from.song, folder: ctxFolder(from.ctx), playlist: from.ctx.type === 'playlist' };
		// Nothing pointed at: the drum's entry keeps the stage, also while a
		// song plays (the owner, Nov 30; it used to turn into that song's disc).
		return null;
	});
	const stageObject = $derived.by((): StageObject => {
		if (shownSong) return songObject(library, shownSong.song, { folder: shownSong.folder, playlist: shownSong.playlist }, !!ownCover[shownSong.song.id], coverUrl);
		if (view === 'trash' || !library.loaded) return { kind: 'blank' };
		return entryObject(library, focused, coverUrl);
	});
	// The disc spins while the song it shows plays, and goes on spinning as
	// the drum moves to other songs with the same cover: it is the same disc
	// on the stage (the owner, Nov 30; it used to freeze on every such step).
	const stagePlaying = $derived.by(() => {
		const now = player.playing && player.current ? library.songs[player.current] : undefined;
		if (!shownSong || !now) return false;
		if (shownSong.song.id === now.id) return true;
		const playing = songObject(library, now, { folder: shownSong.folder, playlist: shownSong.playlist }, !!ownCover[now.id], coverUrl);
		return 'cover' in stageObject && 'cover' in playing && !!playing.cover && playing.kind === stageObject.kind && playing.cover === stageObject.cover;
	});

	function onStageClick() {
		// The disc switches between the folder's picked cover and the song's own.
		if (shownSong && hasOtherCover(library, shownSong.song, shownSong.folder)) {
			ownCover = { ...ownCover, [shownSong.song.id]: !ownCover[shownSong.song.id] };
		}
	}

	// A playlist's background shows while it is in focus.
	const background = $derived(listPlaylist?.background ? listPlaylist : null);

	// -- navigation -----------------------------------------------------------------

	function go(q: Record<string, string> | null) {
		const url = new URL(page.url);
		url.search = '';
		for (const [key, value] of Object.entries(q ?? {})) url.searchParams.set(key, value);
		void goto(url, { keepFocus: true, noScroll: true });
	}

	function openEntry(entry: Entry | undefined) {
		if (!entry) return;
		if (searching && entry.kind === 'folder' && entry.id) {
			closeSearch();
			return go({ folder: entry.id });
		}
		if (entry.kind === 'playlists') return go({ view: 'playlists' });
		if (entry.kind === 'folder' && entry.deeper && entry.id) return go({ folder: entry.id });
		if (listRows.length) {
			mode = 'list';
			listIndex = 0;
		}
	}

	// The same from inside the album: no navigation, the song drum turns to
	// the song where it stands (the owner, Nov 30).
	$effect(() => {
		jump.toSong = (folder, song) => {
			if (mode !== 'list' || searching || listFolder?.id !== folder) return false;
			const at = listRows.findIndex((r) => r.song.id === song && r.ctx.type === 'regular');
			if (at < 0) return false;
			listIndex = at;
			return true;
		};
		return () => {
			jump.toSong = null;
		};
	});

	// ?song= (the player bar's names): open the folder's songs on that one,
	// then drop it from the address so Back and a reload do not jump again.
	$effect(() => {
		const id = params.get('song');
		if (!id || !library.loaded) return;
		if (searching) return closeSearch();
		const folder = folderId ? library.folders[folderId] : undefined;
		const at = folder ? entries.findIndex((e) => e.kind === 'self' && e.id === folder.id) : -1;
		const place = folder ? pick(folder.songs).findIndex((s) => s.id === id) : -1;
		if (folder && at >= 0 && place >= 0) {
			drumIndex = at;
			mode = 'list';
			listIndex = pick(folder.liked).length + place;
		}
		const url = new URL(page.url);
		url.searchParams.delete('song');
		void goto(url, { replaceState: true, keepFocus: true, noScroll: true });
	});

	function back() {
		if (mode === 'list' && !searching) {
			mode = 'drum';
			return;
		}
		if (searching) return closeSearch();
		if (folderId) go(library.parents[folderId] ? { folder: library.parents[folderId]! } : null);
		else if (view !== 'root') go(null);
	}

	function openSearch(initial = '') {
		searching = true;
		query = initial;
		mode = 'drum';
		void tick().then(() => searchInput?.focus());
	}

	function closeSearch() {
		searching = false;
		query = '';
		mode = 'drum';
	}

	// -- playing --------------------------------------------------------------------

	function queueFor(ctx: Context): { ids: string[]; context: string | null } {
		switch (ctx.type) {
			case 'regular':
				return { ids: rows.main.map((r) => r.song.id), context: ctx.folder };
			case 'folder-liked': {
				// The liked part, then the rest of the folder without repeats.
				const liked = rows.liked.map((r) => r.song.id);
				return { ids: [...liked, ...rows.main.map((r) => r.song.id).filter((id) => !liked.includes(id))], context: ctx.folder };
			}
			case 'trash':
				return { ids: [], context: null };
			default:
				return { ids: rows.main.map((r) => r.song.id), context: null };
		}
	}

	/** Under the focused song: its place, whether it plays, artist, length. */
	function songCaption({ row }: SongItem): string {
		const { song, ctx } = row;
		const current = player.current === song.id && player.context === queueFor(ctx).context;
		return [
			row.number || null,
			current ? (player.playing ? 'Playing' : 'Paused') : null,
			ctx.type === 'folder-liked' ? 'Liked' : null,
			song.missing ? 'Audio missing' : song.artist,
			formatTime(song.duration)
		]
			.filter(Boolean)
			.join(' · ');
	}

	function play(song: MusicSong, ctx: Context) {
		if (song.missing || ctx.type === 'trash') return;
		const { ids, context } = queueFor(ctx);
		if (player.current === song.id && player.context === context) return player.toggle();
		player.playList(ids, ids.indexOf(song.id), context);
	}

	// -- changes --------------------------------------------------------------------

	async function act(work: () => Promise<unknown>, done?: string) {
		try {
			await work();
			await library.load();
			if (done) notify(done);
		} catch (err) {
			notify(err instanceof Error ? err.message : String(err), { tone: 'error' });
			void library.load();
		}
	}

	let menu = $state<{ x: number; y: number; items: MenuItem[] } | null>(null);
	let editing = $state<{ kind: 'song' | 'folder' | 'playlist'; id: string } | null>(null);
	let picker = $state<{
		title: string;
		options: { id: string; label: string }[];
		onpick: (id: string) => void;
		oncreate?: (name: string) => void;
	} | null>(null);

	function folderOptions(exclude?: string) {
		return library
			.allFolders()
			.filter(({ folder }) => folder.id !== exclude)
			.map(({ folder, path }) => ({ id: folder.id, label: path }));
	}

	function addToPlaylist(ids: string[]) {
		picker = {
			title: 'Add to playlist',
			options: playlists.map((p) => ({ id: p.id, label: p.name })),
			onpick: (id) => act(() => musicApi.playlistAdd(id, ids)),
			oncreate: (name) => act(() => musicApi.createPlaylist(name, ids))
		};
	}

	async function deleteSongs(ids: string[]) {
		const ok = await confirmDialog(
			ids.length === 1 ? 'Move this song to the trash?' : `Move ${ids.length} songs to the trash?`,
			{ title: 'Delete', confirmLabel: 'Delete', danger: true }
		);
		if (ok) await act(() => musicApi.trash(ids));
	}

	function download(song: MusicSong) {
		const link = document.createElement('a');
		link.href = downloadUrl(song.id);
		link.download = song.file;
		link.click();
	}

	function songMenu(event: { clientX: number; clientY: number }, song: MusicSong, ctx: Context) {
		const ids = [song.id];
		const items: MenuItem[] = [];
		if (ctx.type === 'trash') {
			items.push({ label: 'Restore', run: () => act(() => musicApi.restore(ids)) });
			items.push({
				label: 'Delete for good',
				danger: true,
				run: async () => {
					if (await confirmDialog('Delete this song and its audio for good?', { title: 'Delete for good', confirmLabel: 'Delete', danger: true }))
						await act(() => musicApi.emptyTrash(ids));
				}
			});
		} else {
			const from = ctxFolder(ctx);
			items.push(
				{ label: 'Play next', run: () => player.playNext(ids), disabled: song.missing },
				{ label: 'Add to queue', run: () => player.addToQueue(ids), disabled: song.missing },
				{ label: 'Add to playlist…', run: () => addToPlaylist(ids) }
			);
			if (from) {
				items.push({
					label: 'Move to…',
					run: () => (picker = { title: 'Move to', options: folderOptions(from), onpick: (target) => act(() => musicApi.move({ ids, target, source: from })) })
				});
			}
			items.push(
				{
					label: 'Add to folder…',
					run: () => (picker = { title: 'Add to folder', options: folderOptions(), onpick: (target) => act(() => musicApi.move({ ids, target, copy: true })) })
				},
				{ label: song.liked ? 'Unlike' : 'Like', run: () => act(() => musicApi.like(song.id, !song.liked)) },
				{ label: 'Edit', run: () => (editing = { kind: 'song', id: song.id }) },
				{ label: 'Download', run: () => download(song) }
			);
			if (from) items.push({ label: 'Remove from this folder', run: () => act(() => musicApi.removeFromFolder(from, ids)) });
			if (ctx.type === 'playlist') {
				const list = ctx.playlist;
				items.push({ label: 'Remove from this playlist', run: () => act(() => musicApi.playlistRemove(list, ids)) });
			}
			items.push({ label: 'Delete', danger: true, run: () => deleteSongs(ids) });
		}
		menu = { x: event.clientX, y: event.clientY, items };
	}

	function folderMenu(event: { clientX: number; clientY: number }, f: MusicFolder) {
		menu = {
			x: event.clientX,
			y: event.clientY,
			items: [
				{ label: 'Open', run: () => go({ folder: f.id }) },
				{ label: 'Edit', run: () => (editing = { kind: 'folder', id: f.id }) },
				{ label: 'New folder inside', run: () => newFolder(f.id) },
				{ label: f.pinned ? 'Unpin' : 'Pin to the top', run: () => act(() => musicApi.editFolder(f.id, { pinned: !f.pinned })) },
				{
					label: 'Move to…',
					run: () =>
						(picker = {
							title: `Move ${f.name} to`,
							options: [{ id: '', label: 'Music (the top level)' }, ...folderOptions(f.id)],
							onpick: (target) => act(() => musicApi.moveFolder(f.id, target || null))
						})
				},
				{
					label: 'Delete',
					danger: true,
					run: async () => {
						if (await confirmDialog(`Delete ${f.name} and the folders in it? Songs that are in no other folder go to the trash.`, { title: 'Delete folder', confirmLabel: 'Delete', danger: true }))
							await act(() => musicApi.deleteFolder(f.id));
					}
				}
			]
		};
	}

	function playlistMenu(event: { clientX: number; clientY: number }, p: MusicPlaylist) {
		menu = {
			x: event.clientX,
			y: event.clientY,
			items: [
				{ label: 'Play', run: () => player.playList(pick(p.songs).map((s) => s.id), 0, null) },
				{ label: 'Edit', run: () => (editing = { kind: 'playlist', id: p.id }) },
				{
					label: 'Delete',
					danger: true,
					run: async () => {
						if (await confirmDialog(`Delete the playlist ${p.name}? Its songs stay in their folders.`, { title: 'Delete playlist', confirmLabel: 'Delete', danger: true }))
							await act(() => musicApi.deletePlaylist(p.id));
					}
				}
			]
		};
	}

	function entryMenu(event: MouseEvent, entry: Entry) {
		if ((entry.kind === 'folder' || entry.kind === 'self') && entry.id && library.folders[entry.id]) folderMenu(event, library.folders[entry.id]);
		else if (entry.kind === 'playlist' && entry.id && library.playlists[entry.id]) playlistMenu(event, library.playlists[entry.id]);
	}

	async function newFolder(parent: string | null) {
		const name = await promptDialog('', { title: 'New folder', placeholder: 'Name', confirmLabel: 'Create' });
		if (name?.trim()) await act(() => musicApi.createFolder(name.trim(), parent));
	}

	async function newPlaylist() {
		const name = await promptDialog('', { title: 'New playlist', placeholder: 'Name', confirmLabel: 'Create' });
		if (name?.trim()) await act(() => musicApi.createPlaylist(name.trim()));
	}

	let flash = $state<string | null>(null);
	async function jumpTo(songId: string) {
		const row = root?.querySelector<HTMLElement>(`[data-regular="${CSS.escape(songId)}"]`);
		if (!row) return;
		row.scrollIntoView({ behavior: 'smooth', block: 'center' });
		flash = songId;
		await tick();
		setTimeout(() => (flash = null), 1400);
	}

	// -- long press (touch) ---------------------------------------------------------

	let press: { timer: ReturnType<typeof setTimeout>; x: number; y: number } | null = null;
	function onPressStart(event: PointerEvent, open: (e: { clientX: number; clientY: number }) => void) {
		if (event.pointerType !== 'touch') return;
		const { clientX, clientY } = event;
		press = { x: clientX, y: clientY, timer: setTimeout(() => { press = null; open({ clientX, clientY }); }, 500) };
	}
	function onPressMove(event: PointerEvent) {
		if (press && Math.hypot(event.clientX - press.x, event.clientY - press.y) > 10) onPressEnd();
	}
	function onPressEnd() {
		if (press) clearTimeout(press.timer);
		press = null;
	}

	// -- dragging -------------------------------------------------------------------

	let dragging = $state<Dragging | null>(null);
	let dropMark = $state<string | null>(null);
	let drumDrop = $state<string | null>(null);

	function startDrag(event: DragEvent, drag: Dragging) {
		dragging = drag;
		event.dataTransfer?.setData(DRAG_TYPE, drag.id);
		event.dataTransfer!.effectAllowed = 'copyMove';
	}

	function endDrag() {
		dragging = null;
		dropMark = null;
		drumDrop = null;
	}

	function isFiles(event: DragEvent) {
		return !dragging && Array.from(event.dataTransfer?.types ?? []).includes('Files');
	}

	function half(event: DragEvent): 'before' | 'after' {
		const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
		return event.clientY < rect.top + rect.height / 2 ? 'before' : 'after';
	}

	function reordered(ids: string[], moving: string, target: string, where: 'before' | 'after') {
		const out = ids.filter((id) => id !== moving);
		const at = out.indexOf(target);
		out.splice(where === 'before' ? at : at + 1, 0, moving);
		return out;
	}

	const sameList = (a: Context, b: Context) => JSON.stringify(a) === JSON.stringify(b);
	const orderable = (ctx: Context) => ctx.type === 'regular' || ctx.type === 'folder-liked' || ctx.type === 'liked' || ctx.type === 'playlist';

	function overRow(event: DragEvent, song: MusicSong, ctx: Context) {
		if (dragging?.kind === 'song' && orderable(ctx) && sameList(dragging.ctx, ctx) && dragging.id !== song.id) {
			event.preventDefault();
			dropMark = `${song.id}:${half(event)}`;
		}
	}

	function dropOnRow(event: DragEvent, song: MusicSong, ctx: Context) {
		const drag = dragging;
		endDrag();
		if (drag?.kind !== 'song' || !sameList(drag.ctx, ctx) || drag.id === song.id) return;
		event.preventDefault();
		const where = half(event);
		if (ctx.type === 'regular') {
			const f = library.folders[ctx.folder];
			const songs = reordered(f.songs, drag.id, song.id, where);
			f.songs = songs;
			void act(() => musicApi.orderFolder(ctx.folder, { songs }));
		} else if (ctx.type === 'folder-liked') {
			const f = library.folders[ctx.folder];
			const liked = reordered(f.liked, drag.id, song.id, where);
			f.liked = liked;
			void act(() => musicApi.orderFolder(ctx.folder, { liked }));
		} else if (ctx.type === 'liked') {
			const liked = reordered(library.liked, drag.id, song.id, where);
			library.liked = liked;
			void act(() => musicApi.orderLiked(liked));
		} else if (ctx.type === 'playlist') {
			const p = library.playlists[ctx.playlist];
			const songs = reordered(p.songs, drag.id, song.id, where);
			p.songs = songs;
			void act(() => musicApi.editPlaylist(ctx.playlist, { songs }));
		}
	}

	/** A song or files over a drum entry: folders take songs and files,
	 * playlists take songs, Liked likes. */
	function overEntry(event: DragEvent, entry: Entry) {
		const folderish = (entry.kind === 'folder' || entry.kind === 'self') && !!entry.id;
		const takes = isFiles(event) ? folderish : dragging?.kind === 'song' && (folderish || entry.kind === 'playlist' || entry.kind === 'liked');
		if (!takes) return;
		event.preventDefault();
		if (event.dataTransfer) event.dataTransfer.dropEffect = event.altKey ? 'copy' : 'move';
		drumDrop = entry.key;
	}

	async function dropOnEntry(event: DragEvent, entry: Entry) {
		event.preventDefault();
		event.stopPropagation();
		const drag = dragging;
		endDrag();
		const target = entry.id;
		if (!drag && event.dataTransfer) {
			if ((entry.kind === 'folder' || entry.kind === 'self') && target) await upload(await filesFromDrop(event.dataTransfer, target));
			return;
		}
		if (drag?.kind !== 'song') return;
		if ((entry.kind === 'folder' || entry.kind === 'self') && target) {
			const source = ctxFolder(drag.ctx);
			const copy = event.altKey || !source;
			if (source === target) return;
			const name = library.folders[target]?.name ?? '';
			await act(() => musicApi.move({ ids: [drag.id], target, source, copy }), copy ? `Added to ${name}` : `Moved to ${name}`);
		} else if (entry.kind === 'playlist' && target) {
			await act(() => musicApi.playlistAdd(target, [drag.id]), `Added to ${library.playlists[target]?.name ?? 'the playlist'}`);
		} else if (entry.kind === 'liked') {
			await act(() => musicApi.like(drag.id, true));
		}
	}

	function overCrumb(event: DragEvent, target: string | null) {
		if (dragging?.kind === 'song' && target && target !== folderId) {
			event.preventDefault();
			dropMark = `crumb:${target}`;
		}
	}

	async function dropOnCrumb(event: DragEvent, target: string | null) {
		event.preventDefault();
		const drag = dragging;
		endDrag();
		if (drag?.kind === 'song' && target) {
			const source = ctxFolder(drag.ctx);
			await act(() => musicApi.move({ ids: [drag.id], target, source, copy: event.altKey || !source }));
		}
	}

	function overPage(event: DragEvent) {
		if (isFiles(event)) event.preventDefault();
	}

	async function dropOnPage(event: DragEvent) {
		if (!isFiles(event) || !event.dataTransfer) return;
		event.preventDefault();
		await upload(await filesFromDrop(event.dataTransfer, folderId));
	}

	let fileInput: HTMLInputElement | undefined = $state();
	let folderInput: HTMLInputElement | undefined = $state();

	async function upload(items: Awaited<ReturnType<typeof filesFromDrop>>) {
		if (!uploads.add(items)) notify('Nothing there EXSCALIA can play', { tone: 'error' });
	}

	$effect(() => {
		if (!uploads.active && uploads.files > 0) void library.load();
	});

	// -- keys -----------------------------------------------------------------------


	function onKeydown(event: KeyboardEvent) {
		if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || menu || editing || picker || omniaOpen) return;
		const target = event.target as HTMLElement | null;
		const typing = !!target?.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"], .cm-editor');
		if (typing) {
			if (event.key === 'Escape' && target === searchInput) {
				event.preventDefault();
				closeSearch();
				searchInput?.blur();
			} else if ((event.key === 'ArrowDown' || event.key === 'Enter') && target === searchInput) {
				event.preventDefault();
				searchInput?.blur();
				if (listRows.length && (!entries.length || event.key === 'Enter')) {
					mode = 'list';
					listIndex = 0;
				}
			}
			return;
		}
		const key = event.key;
		if (key === ' ' && player.current) {
			event.preventDefault();
			player.toggle();
		} else if (key === 'ArrowDown' || key === 'ArrowUp') {
			event.preventDefault();
			const delta = key === 'ArrowDown' ? 1 : -1;
			if (listing) listIndex = Math.max(0, Math.min(listRows.length - 1, listIndex + delta));
			else drumIndex = Math.max(0, Math.min(entries.length - 1, drumIndex + delta));
		} else if (key === 'ArrowRight' || key === 'Enter') {
			event.preventDefault();
			if (listing) {
				const row = listRows[listIndex];
				if (row && key === 'Enter') play(row.song, row.ctx);
			} else openEntry(focused);
		} else if (key === 'ArrowLeft' || key === 'Escape' || key === 'Backspace') {
			event.preventDefault();
			back();
		} else if (key.length === 1 && /\S/.test(key) && key !== '?') {
			// ("?" is the app's shortcut sheet.)
			event.preventDefault();
			openSearch(key);
		}
	}

	const depth = $derived(view === 'folder' ? trail.length + 1 : view === 'root' ? 1 : 2);
	const lineFill = $derived(entries.length > 1 ? drumIndex / (entries.length - 1) : 0);
</script>

<svelte:window onkeydown={onKeydown} />

{#snippet songRow(row: Row, index: number)}
	{@const { song, ctx } = row}
	{@const context = queueFor(ctx).context}
	{@const current = player.current === song.id && player.context === context}
	<li
		class="row"
		class:current
		class:kbd={mode === 'list' && index === listIndex}
		class:missing={song.missing}
		class:flash={flash === song.id && ctx.type === 'regular'}
		class:mark-before={dropMark === `${song.id}:before`}
		class:mark-after={dropMark === `${song.id}:after`}
		data-regular={ctx.type === 'regular' ? song.id : undefined}
		data-row={song.id}
		draggable={ctx.type !== 'trash'}
		ondragstart={(e) => startDrag(e, { kind: 'song', id: song.id, ctx })}
		ondragend={endDrag}
		ondragover={(e) => overRow(e, song, ctx)}
		ondrop={(e) => dropOnRow(e, song, ctx)}
		onmouseenter={() => (hovered = { song, ctx })}
		onmouseleave={() => hovered?.song.id === song.id && (hovered = null)}
		oncontextmenu={(e) => { e.preventDefault(); songMenu(e, song, ctx); }}
		onpointerdown={(e) => onPressStart(e, (p) => songMenu(p, song, ctx))}
		onpointermove={onPressMove}
		onpointerup={onPressEnd}
		onpointercancel={onPressEnd}
	>
		{#if row.regularNumber !== null}
			<button type="button" class="num jump" title="Show in the folder" onclick={() => jumpTo(song.id)}>
				<span class="liked-mark"><Glyph name="heart" filled /></span>
				<span class="hover-num">{String(row.regularNumber).padStart(2, '0')}</span>
			</button>
		{:else}
			<span class="num">
				{#if current && player.playing}<Glyph name="pause" filled />{:else}{row.number}{/if}
			</span>
		{/if}
		<button type="button" class="song" disabled={song.missing && ctx.type !== 'trash'} onclick={() => play(song, ctx)}>
			{#if coverIn(song, ctxFolder(ctx))}
				<img class="thumb" src={coverIn(song, ctxFolder(ctx))} alt="" loading="lazy" />
			{:else}
				<span class="thumb blank"></span>
			{/if}
			<span class="names">
				<span class="title">{song.title}</span>
				<span class="artist">{song.missing ? 'Audio missing' : (song.artist ?? '')}</span>
			</span>
			<span class="len">{formatTime(song.duration)}</span>
		</button>
		{#if ctx.type === 'trash'}
			<button type="button" class="pill" onclick={() => act(() => musicApi.restore([song.id]))}>Restore</button>
		{:else}
			<button type="button" class="more" title="More" aria-label="More" onclick={(e) => songMenu(e, song, ctx)}>
				<Glyph name="dots" />
			</button>
		{/if}
	</li>
{/snippet}

<div
	class="music"
	class:dark
	class:listing
	class:trash={view === 'trash'}
	bind:this={root}
	role="region"
	aria-label="Music"
	ondragover={overPage}
	ondrop={dropOnPage}
>
	<div class="grade" aria-hidden="true"></div>
	{#if background?.background}
		<div
			class="backdrop"
			aria-hidden="true"
			style:background-image="url({coverUrl(background.background)})"
			style:filter="blur({background.blur / 4}px) brightness({1 - background.dim / 100})"
		></div>
	{/if}

	<header class="top">
		<nav class="path" aria-label="Path">
			<button type="button" class="crumb" class:here={view === 'root' && !searching} onclick={() => { closeSearch(); go(null); }}>Music</button>
			{#if view === 'folder'}
				{#each trail as step (step.id)}
					<span class="sep" aria-hidden="true">/</span>
					<button
						type="button"
						class="crumb"
						class:here={step.id === folderId}
						class:mark={dropMark === `crumb:${step.id}`}
						ondragover={(e) => overCrumb(e, step.id)}
						ondrop={(e) => dropOnCrumb(e, step.id)}
						onclick={() => go({ folder: step.id })}>{step.name}</button
					>
				{/each}
			{:else if view === 'playlists'}
				<span class="sep">/</span><span class="crumb here">Playlists</span>
			{:else if view === 'trash'}
				<span class="sep">/</span><span class="crumb here">Trash</span>
			{/if}
		</nav>
		{#if searching}
			<input
				class="search"
				bind:this={searchInput}
				bind:value={query}
				placeholder="Search"
				aria-label="Search music"
				spellcheck="false"
				autocomplete="off"
			/>
		{/if}
		<div class="tools">
			{#if view === 'playlists'}
				<button type="button" class="icon" title="New playlist" aria-label="New playlist" onclick={newPlaylist}><Glyph name="plus" /></button>
			{:else if view === 'trash'}
				{#if library.trashed.length}
					<button
						type="button"
						class="pill danger"
						onclick={async () => {
							if (await confirmDialog(`Delete ${library.trashed.length} songs and their audio for good?`, { title: 'Empty trash', confirmLabel: 'Empty trash', danger: true }))
								await act(() => musicApi.emptyTrash());
						}}>Empty trash</button
					>
				{/if}
			{:else}
				<button type="button" class="icon" title="Search" aria-label="Search" onclick={() => openSearch()}><Glyph name="search" /></button>
				<button type="button" class="icon" title="New folder" aria-label="New folder" onclick={() => newFolder(folderId)}><Glyph name="folder" /></button>
				<button type="button" class="icon" title="Add songs" aria-label="Add songs" onclick={() => fileInput?.click()}><Glyph name="plus" /></button>
				<button type="button" class="icon" title="Add a folder of songs" aria-label="Add a folder of songs" onclick={() => folderInput?.click()}><Glyph name="grid" /></button>
			{/if}
			<!-- The section's own conversation, as in Recipes and Media. Typing
			     here searches, so there is no K for it. -->
			<MediaChatPopover inline bind:open={omniaOpen} hub={{ key: 'music:hub', title: 'Music' }} media={false} placeholder="Ask OMNIA…" />
		</div>
		<input bind:this={fileInput} type="file" multiple accept="audio/*,.flac,.opus,.aif,.aiff,.m4a" hidden
			onchange={(e) => { upload(filesFromInput(e.currentTarget.files!, folderId)); e.currentTarget.value = ''; }} />
		<input bind:this={folderInput} type="file" webkitdirectory hidden
			onchange={(e) => { upload(filesFromInput(e.currentTarget.files!, folderId)); e.currentTarget.value = ''; }} />
	</header>

	<section class="stage-col" aria-label="Now showing">
		<!-- A mouse nicety, never focused: a focused stage drew the focus ring
		     round the whole column at the next key press. -->
		<button type="button" class="stage-hit" tabindex="-1" aria-label="Switch cover" onmousedown={(e) => e.preventDefault()} onclick={onStageClick}>
			<Stage object={stageObject} playing={stagePlaying} turn={stageTurn} />
		</button>
		{#if view !== 'trash'}
			<div class="meter" aria-hidden="true">
				<span class="line"><span style:width="{lineFill * 100}%"></span></span>
				<span class="dots">{#each Array(Math.min(depth, 5)) as _, i (i)}<i></i>{/each}</span>
			</div>
		{/if}
	</section>

	{#if view !== 'trash'}
		<section class="drum-col" aria-label="Library">
			{#key swapKey}
			<div class="level" in:levelIn out:levelOut>
			{#if listing}
				{#if mode === 'list' && !searching}
					<button type="button" class="back" onclick={back}><Glyph name="back" /> {focused?.label ?? ''}</button>
				{/if}
				<Drum
					entries={songItems}
					dense
					{compact}
					label="Songs"
					bind:index={listIndex}
					caption={songCaption}
					dropKey={dropMark && dragging?.kind === 'song' ? `${dragging.ctx.type}:${dropMark.split(':')[0]}` : null}
					onopen={(item) => play(item.row.song, item.row.ctx)}
					onmenu={(e, item) => songMenu(e, item.row.song, item.row.ctx)}
					draggable={() => true}
					ondragstart={(e, item) => startDrag(e, { kind: 'song', id: item.row.song.id, ctx: item.row.ctx })}
					ondragend={endDrag}
					ondragover={(e, item) => overRow(e, item.row.song, item.row.ctx)}
					ondragleave={() => (dropMark = null)}
					ondrop={(e, item) => dropOnRow(e, item.row.song, item.row.ctx)}
					inset={0.28}
				/>
			{:else if library.loaded && !entries.length && !searching}
				<p class="quiet">Empty</p>
			{:else if searching && query.trim() && !entries.length && !listRows.length}
				<p class="quiet">Nothing matches</p>
			{:else}
				<Drum
					{entries}
					{compact}
					bind:index={drumIndex}
					dropKey={drumDrop}
					onopen={openEntry}
					onmenu={entryMenu}
					ondragover={overEntry}
					ondragleave={(e) => drumDrop === e.key && (drumDrop = null)}
					ondrop={dropOnEntry}
					inset={0.28}
				/>
			{/if}
			</div>
			{/key}
		</section>
	{/if}

	<!-- The trash, the one place songs are still a plain list. -->
	{#if view === 'trash'}
		<section class="list-col" aria-label="Trash">
			<ol class="songs">
				{#each rows.main as row, i (row.song.id)}{@render songRow(row, i)}{/each}
			</ol>
		</section>
	{/if}

	<footer class="foot">
		<span class="caption">
			{#if view === 'trash'}
				Trash
			{:else if library.trashed.length}
				<button type="button" class="trash-link" onclick={() => go({ view: 'trash' })}>Trash · {library.trashed.length}</button>
			{/if}
		</span>
		{#if focused?.kind === 'recent' && !searching}
			<div class="switch" role="group" aria-label="Recent">
				<button type="button" class:on={recentKind === 'played'} aria-pressed={recentKind === 'played'} onclick={() => (recentKind = 'played')}>Played</button>
				<button type="button" class:on={recentKind === 'added'} aria-pressed={recentKind === 'added'} onclick={() => (recentKind = 'added')}>Added</button>
			</div>
		{/if}
		{#if uploads.files > 0}
			<div class="uploads" role="status">
				{#if uploads.active}
					{uploads.done} of {uploads.files} · {formatBytes(uploads.sent)} of {formatBytes(uploads.total)}
					<span class="bar"><span style:width="{uploads.total ? (uploads.sent / uploads.total) * 100 : 0}%"></span></span>
				{:else}
					Added {uploads.files - uploads.failed.length - uploads.duplicates.length} of {uploads.files}
					{#if uploads.duplicates.length} · {uploads.duplicates.length} already here{/if}
					{#if uploads.failed.length} · failed: {uploads.failed.slice(0, 3).map((f) => f.name).join(', ')}{/if}
				{/if}
			</div>
		{/if}
	</footer>
</div>

{#if menu}
	<Menu x={menu.x} y={menu.y} items={menu.items} onclose={() => (menu = null)} />
{/if}
{#if picker}
	<Picker title={picker.title} options={picker.options} onpick={picker.onpick} oncreate={picker.oncreate} onclose={() => (picker = null)} />
{/if}
{#if editing}
	<EditDialog kind={editing.kind} id={editing.id} onclose={() => (editing = null)} />
{/if}

<style>
	/* saetyrn.com's palette, light and dark, scoped to the page. */
	.music {
		--music-base: #e7e9f0;
		--music-ink: #0f172a;
		--music-dim: #c4cbd8;
		--music-faint: rgba(100, 108, 128, 0.7);
		--music-line: rgba(15, 23, 42, 0.12);
		--music-hover: rgba(15, 23, 42, 0.05);
		--stage-backdrop: #e3e5ed;
		position: relative;
		height: 100%;
		display: grid;
		/* The page in thirds; the stage, drum and list are placed on them below. */
		grid-template-columns: repeat(3, minmax(0, 1fr));
		grid-template-rows: auto 1fr auto;
		grid-template-areas:
			'top top top'
			'stage drum list'
			'foot foot foot';
		overflow: hidden;
		isolation: isolate;
		background: var(--music-base);
		color: var(--music-ink);
	}
	.music.dark {
		--music-base: #0b0b11;
		--music-ink: #eef1f8;
		--music-dim: #3d4456;
		--music-faint: rgba(160, 166, 190, 0.6);
		--music-line: rgba(238, 241, 248, 0.12);
		--music-hover: rgba(238, 241, 248, 0.06);
		--stage-backdrop: #0d0d14;
	}
	.music.trash {
		grid-template-columns: minmax(240px, 32%) 1fr;
		grid-template-areas:
			'top top'
			'stage list'
			'foot foot';
	}

	/* The broadcast look: a soft grade, scanlines and grain, above the page
	   and under nothing interactive. */
	.grade {
		position: absolute;
		inset: 0;
		z-index: 30;
		pointer-events: none;
		background:
			repeating-linear-gradient(to bottom, rgba(10, 15, 35, 0.035) 0 1px, transparent 1px 3px),
			linear-gradient(rgba(66, 112, 245, 0.05), rgba(66, 112, 245, 0.05));
		mix-blend-mode: multiply;
	}
	.dark .grade {
		background:
			repeating-linear-gradient(to bottom, rgba(0, 0, 0, 0.25) 0 1px, transparent 1px 3px),
			linear-gradient(rgba(19, 32, 77, 0.1), rgba(19, 32, 77, 0.1));
		mix-blend-mode: normal;
	}
	.grade::after {
		content: '';
		position: absolute;
		inset: 0;
		opacity: 0.05;
		background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='140' height='140'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='2'/%3E%3C/filter%3E%3Crect width='140' height='140' filter='url(%23n)'/%3E%3C/svg%3E");
	}
	.backdrop {
		position: absolute;
		inset: -40px;
		z-index: 0;
		background-size: cover;
		background-position: center;
		pointer-events: none;
	}

	.top {
		grid-area: top;
		position: relative;
		z-index: 2;
		display: flex;
		align-items: center;
		gap: 14px;
		padding: 18px 28px 6px;
	}
	.path {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px;
		font-family: 'Sitka Subheading', 'Times New Roman', serif;
		font-size: 22px;
		letter-spacing: -0.02em;
		min-width: 0;
	}
	.crumb {
		padding: 2px 6px;
		border: 1px solid transparent;
		border-radius: 6px;
		background: transparent;
		color: var(--music-faint);
		font: inherit;
		cursor: pointer;
		transition: color 200ms ease, background-color 200ms ease;
	}
	.crumb:hover {
		color: var(--music-ink);
		background: var(--music-hover);
	}
	.crumb.here {
		color: var(--music-ink);
	}
	.crumb.mark {
		border-color: var(--music-ink);
	}
	.sep {
		color: var(--music-faint);
	}
	.search {
		flex: 1;
		max-width: 360px;
		padding: 8px 12px;
		border: 1px solid var(--music-line);
		border-radius: 8px;
		background: transparent;
		color: var(--music-ink);
		font: inherit;
		font-size: 16px;
		outline: none;
	}
	.search:focus {
		border-color: var(--music-ink);
	}
	.tools {
		margin-left: auto;
		display: flex;
		gap: 2px;
	}
	.icon {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 36px;
		height: 36px;
		border: 0;
		border-radius: 8px;
		background: transparent;
		color: var(--music-faint);
		cursor: pointer;
	}
	.icon:hover {
		color: var(--music-ink);
		background: var(--music-hover);
	}
	.icon :global(svg) {
		width: 19px;
		height: 19px;
	}
	.pill {
		padding: 6px 12px;
		border: 1px solid var(--music-line);
		border-radius: 999px;
		background: transparent;
		color: var(--music-ink);
		font: inherit;
		font-size: 13px;
		cursor: pointer;
	}
	.pill.danger {
		color: var(--danger);
	}

	.stage-col {
		grid-area: stage;
		position: relative;
		z-index: 1;
		display: flex;
		flex-direction: column;
		min-height: 0;
	}
	.stage-hit {
		flex: 1;
		min-height: 0;
		padding: 0;
		border: 0;
		background: none;
		cursor: default;
	}
	.meter {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 10px;
		padding-bottom: 18px;
	}
	.line {
		width: 120px;
		height: 2px;
		background: var(--music-line);
	}
	.line span {
		display: block;
		height: 100%;
		background: var(--music-ink);
		transition: width 400ms cubic-bezier(0.25, 0.1, 0.25, 1);
	}
	.dots {
		display: flex;
		gap: 7px;
	}
	.dots i {
		width: 5px;
		height: 5px;
		border-radius: 50%;
		background: var(--music-faint);
	}

	.drum-col {
		grid-area: drum;
		position: relative;
		z-index: 1;
		min-height: 0;
	}
	/* One per level; two overlap while one leaves and the next comes in. */
	.level {
		position: absolute;
		inset: 0;
	}
	/* The arc sweeps left under the stage, as on saetyrn.com. */
	.drum-col :global(.drum) {
		overflow: visible;
	}
	.list-col {
		grid-area: list;
		position: relative;
		z-index: 1;
		min-height: 0;
		overflow-y: auto;
		padding: 8px 20px 24px 8px;
	}
	.quiet {
		margin: 40px 24px;
		color: var(--music-faint);
		font-family: 'Sitka Subheading', 'Times New Roman', serif;
		font-size: 28px;
	}
	/* An opened entry's songs take the words' place as a dense drum; its way
	   back sits over the drum's top, where the words start. */
	.back {
		position: absolute;
		top: 0;
		left: calc(28% + 14px);
		z-index: 3;
		display: inline-flex;
		align-items: center;
		gap: 6px;
		min-height: 32px;
		margin: 0 0 6px 4px;
		padding: 0 6px;
		border: 0;
		background: none;
		color: var(--music-ink);
		font: inherit;
		font-size: 13px;
		cursor: pointer;
	}
	.back :global(svg) {
		width: 16px;
		height: 16px;
	}
	/* Upload progress, in the footer so it shows whichever side is open. */
	.uploads {
		display: flex;
		align-items: center;
		gap: 10px;
		min-width: 0;
		max-width: 50%;
		margin-left: auto;
		font-size: 12px;
		color: var(--music-faint);
	}
	.uploads .bar {
		flex: 0 0 120px;
		height: 2px;
		background: var(--music-line);
	}
	.uploads .bar span {
		display: block;
		height: 100%;
		background: var(--music-ink);
	}

	ol {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 4px;
		border-radius: 8px;
		border-top: 2px solid transparent;
		border-bottom: 2px solid transparent;
		transition: background-color 150ms ease;
	}
	.row:hover,
	.row.kbd {
		background: var(--music-hover);
	}
	.row.current {
		background: var(--music-hover);
		box-shadow: inset 2px 0 0 var(--music-ink);
	}
	.row.missing {
		opacity: 0.5;
	}
	.row.flash {
		background: var(--accent-soft);
	}
	.row.mark-before {
		border-top-color: var(--music-ink);
	}
	.row.mark-after {
		border-bottom-color: var(--music-ink);
	}
	.num {
		width: 30px;
		flex: none;
		display: inline-flex;
		justify-content: flex-end;
		color: var(--music-faint);
		font-size: 12px;
		font-variant-numeric: tabular-nums;
	}
	.num :global(svg) {
		width: 13px;
		height: 13px;
	}
	.jump {
		padding: 0;
		border: 0;
		background: none;
		font: inherit;
		cursor: pointer;
	}
	.jump .hover-num {
		display: none;
		text-decoration: underline;
		text-underline-offset: 3px;
	}
	.row:hover .jump .hover-num,
	.jump:focus-visible .hover-num {
		display: inline;
	}
	.row:hover .jump .liked-mark,
	.jump:focus-visible .liked-mark {
		display: none;
	}
	.song {
		flex: 1;
		min-width: 0;
		display: flex;
		align-items: center;
		gap: 12px;
		padding: 6px 4px;
		border: 0;
		background: transparent;
		color: var(--music-ink);
		font: inherit;
		text-align: left;
		cursor: pointer;
	}
	.song:disabled {
		cursor: default;
	}
	.thumb {
		width: 36px;
		height: 36px;
		flex: none;
		border-radius: 4px;
		object-fit: cover;
	}
	.thumb.blank {
		background: var(--music-line);
	}
	.names {
		flex: 1;
		min-width: 0;
		display: flex;
		flex-direction: column;
	}
	.title,
	.artist {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.title {
		font-size: 14px;
	}
	.artist {
		font-size: 12px;
		color: var(--music-faint);
	}
	.len {
		flex: none;
		color: var(--music-faint);
		font-size: 12px;
		font-variant-numeric: tabular-nums;
	}
	.more {
		flex: none;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 32px;
		height: 32px;
		border: 0;
		border-radius: 6px;
		background: transparent;
		color: var(--music-faint);
		cursor: pointer;
		opacity: 0;
	}
	.row:hover .more,
	.more:focus-visible {
		opacity: 1;
	}
	.more :global(svg) {
		width: 17px;
		height: 17px;
	}

	.foot {
		grid-area: foot;
		position: relative;
		z-index: 2;
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: 0 28px 14px;
		min-height: 36px;
	}
	.caption,
	.trash-link {
		font-size: 11px;
		letter-spacing: 0.12em;
		text-transform: uppercase;
		color: var(--music-faint);
	}
	.trash-link {
		padding: 4px 0;
		border: 0;
		background: none;
		cursor: pointer;
	}
	.trash-link:hover {
		color: var(--music-ink);
	}
	.switch {
		position: absolute;
		left: 50%;
		translate: -50% 0;
		display: flex;
		padding: 3px;
		border: 1px solid var(--music-line);
		border-radius: 999px;
	}
	.switch button {
		padding: 6px 16px;
		border: 0;
		border-radius: 999px;
		background: transparent;
		color: var(--music-faint);
		font: inherit;
		font-size: 13px;
		cursor: pointer;
		transition: background-color 200ms ease, color 200ms ease;
	}
	.switch button.on {
		background: var(--music-ink);
		color: var(--music-base);
	}


	/* Wider screens, after the owner's mockup (Nov 29), in thirds of the page
	   (W): the object is centred at 0.27 W and the words start at 0.64 W.
	   The stage spans the first two thirds less 10.5% left and 29.5% right
	   (0.07 to 0.47 W); the drum runs from the page's middle to the edge with
	   its words 28% of the way in; an opened entry's songs are a dense drum
	   in the same place. */
	@media (min-width: 761px) {
		.music:not(.trash) .stage-col {
			grid-column: 1 / 3;
			grid-row: 2;
			margin: 0 29.5% 0 10.5%;
		}
		.music:not(.trash) .drum-col {
			grid-column: 2 / 4;
			grid-row: 2;
			margin-left: 25%;
		}
	}

	/* Phones: the stage on top, the drum below; opening an entry shows its
	   songs in the drum's place, with a way back. */
	@media (max-width: 760px) {
		.music,
		.music.trash {
			grid-template-columns: 1fr;
			grid-template-rows: auto 30vh 1fr auto;
			grid-template-areas: 'top' 'stage' 'drum' 'foot';
		}
		.top {
			padding: 12px var(--m-gutter) 0;
		}
		.path {
			font-size: var(--m-title);
		}
		.icon {
			width: 44px;
			height: 44px;
		}
		.meter {
			padding-bottom: 6px;
		}
		.list-col {
			grid-area: drum;
			padding: 4px var(--m-gutter) 16px;
		}
		.back {
			left: var(--m-gutter);
			min-height: 44px;
			margin: 0;
			font-size: var(--m-row-text);
		}
		.back :global(svg) {
			width: 18px;
			height: 18px;
		}
		.row {
			min-height: var(--m-row-h);
		}
		.more {
			opacity: 1;
			width: 44px;
			height: 44px;
		}
		.foot {
			padding: 0 var(--m-gutter) 10px;
		}
	}
</style>
