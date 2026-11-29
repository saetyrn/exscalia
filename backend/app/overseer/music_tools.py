"""OMNIA's music tools (MUSIC.md section 7).

`music_player` is always offered, so "skip this" works from any chat. The
rest form the `music` domain, loaded on /music or with use_tools("music").

Every change goes through the same service layer the API uses
(app/music_edit.py, app/music_session.py), and every change to the library
is recorded against the vault's `music/` records so Undo reverts it
(actions.py reloads the library after an undo). The player session lives
outside git and is not undoable, like navigation.

Songs can be named by id, by their number in a folder ("songs 3-6 of Rap"),
in the liked part, a playlist or Liked, or by a search. Folders by id, name
or path ("Rap/2019"). Song details come from the files' tags, so every
result that carries them is outside text (overseer/tools.py classes them).
"""
from __future__ import annotations

import random
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import media_lookup, music, music_cache, music_edit, music_fill, music_lookup, music_session
from .. import music_export as exports
from ..music import MusicError
from ..music_history import history
from ..tz import user_tz
from .tool_expansion import _offer_image_urls, _image_url_offered, _record, _tool

MUSIC_PATHS = [music.MUSIC_DIR]
MUSIC_REFRESH = ["music"]


def _lib(state) -> music.MusicLibrary:
    return music.library(state)


# -- naming things ----------------------------------------------------------------


def _path(lib: music.MusicLibrary, folder_id: str) -> str:
    return " / ".join(f["name"] for f in _trail(lib, folder_id))


def _trail(lib: music.MusicLibrary, folder_id: str) -> list[dict]:
    parents = lib.parents()
    out, at, seen = [], folder_id, set()
    while at and at in lib.folders and at not in seen:
        seen.add(at)
        out.insert(0, lib.folders[at])
        at = parents.get(at)
    return out


def _folder(lib: music.MusicLibrary, ref: Any) -> dict:
    """A folder by id, by path ("Rap/2019") or by name, ignoring case."""
    text = str(ref or "").strip()
    if not text:
        raise MusicError(400, "Name a folder")
    if text in lib.folders:
        return lib.folders[text]
    parts = [p.strip() for p in text.strip("/").split("/") if p.strip()]
    if len(parts) > 1:
        siblings: list[str] = lib.root
        found = None
        for part in parts:
            found = next((lib.folders[f] for f in siblings if lib.folders[f]["name"].casefold() == part.casefold()), None)
            if found is None:
                raise MusicError(404, f"No folder at {text}")
            siblings = found["children"]
        return found  # type: ignore[return-value]
    named = [f for f in lib.folders.values() if f["name"].casefold() == text.casefold()]
    if len(named) == 1:
        return named[0]
    if len(named) > 1:
        paths = ", ".join(_path(lib, f["id"]) for f in named)
        raise MusicError(409, f"More than one folder is called {text}: {paths}. Give the path.")
    raise MusicError(404, f"No folder called {text}")


def _playlist(lib: music.MusicLibrary, ref: Any) -> dict:
    text = str(ref or "").strip()
    if text in lib.playlists:
        return lib.playlists[text]
    named = [p for p in lib.playlists.values() if p["name"].casefold() == text.casefold()]
    if len(named) == 1:
        return named[0]
    raise MusicError(404 if not named else 409, f"No single playlist called {text}")


def _numbers(spec: Any) -> list[int]:
    """3, [3, 4], "3-6", "3, 5, 8-10" -> numbers, in order."""
    items = spec if isinstance(spec, list) else [spec]
    out: list[int] = []
    for item in items:
        for part in re.split(r"[,\s]+", str(item)):
            if not part:
                continue
            match = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part) or re.fullmatch(r"(\d+)", part)
            if not match:
                raise MusicError(400, f"Not a song number: {part}")
            lo = int(match.group(1))
            hi = int(match.group(match.lastindex or 1))
            out.extend(range(lo, hi + 1) if hi >= lo else range(lo, hi - 1, -1))
    return list(dict.fromkeys(out))


def _live(lib: music.MusicLibrary, ids: list[str]) -> list[str]:
    return [s for s in ids if s in lib.songs and not lib.songs[s].get("trashed")]


def _search(lib: music.MusicLibrary, query: str, limit: int = 50) -> list[str]:
    words = music_lookup.fold(query).split()
    if not words:
        return []
    out = []
    for song in lib.songs.values():
        if song.get("trashed"):
            continue
        hay = music_lookup.fold(" ".join(str(song.get(k) or "") for k in ("title", "artist", "album")))
        if all(w in hay for w in words):
            out.append(song["id"])
    return out[:limit]


def _songs(lib: music.MusicLibrary, inp: dict) -> list[str]:
    """The songs a call names: ids, or numbers in a folder (its liked part
    with `liked_part`), a playlist or Liked, or a search."""
    if inp.get("songs"):
        ids = [str(s) for s in inp["songs"]]
        missing = [s for s in ids if s not in lib.songs]
        if missing:
            raise MusicError(404, f"No song with id {missing[0]}")
        return ids
    numbers = _numbers(inp["numbers"]) if inp.get("numbers") not in (None, "", []) else None
    if inp.get("folder"):
        folder = _folder(lib, inp["folder"])
        order = folder["liked"] if inp.get("liked_part") else folder["songs"]
        order = _live(lib, order)
    elif inp.get("playlist"):
        order = _live(lib, _playlist(lib, inp["playlist"])["songs"])
    elif inp.get("liked"):
        order = _live(lib, lib.liked)
    elif inp.get("query"):
        found = _search(lib, str(inp["query"]))
        if not found:
            raise MusicError(404, f"No song matches {inp['query']}")
        return found if numbers is None else [found[n - 1] for n in numbers if 0 < n <= len(found)]
    else:
        raise MusicError(400, "Name the songs: ids, a folder or playlist with numbers, liked, or a query")
    if numbers is None:
        return order
    bad = [n for n in numbers if not 0 < n <= len(order)]
    if bad:
        raise MusicError(400, f"There is no song {bad[0]} there; it holds {len(order)}")
    return [order[n - 1] for n in numbers]


def _song_out(lib: music.MusicLibrary, song_id: str, number: int | None = None) -> dict:
    s = lib.songs[song_id]
    out = {
        "id": song_id,
        "title": s.get("title"),
        "artist": s.get("artist"),
        "album": s.get("album"),
        "year": s.get("year"),
        "genre": s.get("genre"),
        "duration": round(s.get("duration") or 0),
        "liked": bool(s.get("liked")),
        "has_cover": bool(s.get("cover")),
        "folders": [_path(lib, f["id"]) for f in lib.folders.values() if song_id in f["songs"]],
    }
    if number is not None:
        out["number"] = number
    if s.get("missing"):
        out["audio_missing"] = True
    if s.get("manual"):
        out["typed_by_owner"] = s["manual"]
    return out


def _folder_out(lib: music.MusicLibrary, folder: dict) -> dict:
    return {
        "id": folder["id"],
        "path": _path(lib, folder["id"]),
        "songs": len(_live(lib, folder["songs"])),
        "subfolders": [lib.folders[c]["name"] for c in folder["children"] if c in lib.folders],
        "cover": bool(folder.get("cover")),
        "colour": folder.get("colour"),
        "glyph": folder.get("glyph"),
        "pinned": bool(folder.get("pinned")),
    }


async def _changed(state, thread_id: str, tool: str, summary: str, result: dict, extra_paths=()) -> dict:
    # A downloaded cover (extra_paths) stays out of the commit: by the time
    # this is undone the same picture may be another song's cover too, and
    # the revert would delete it from under it. The autosave keeps it.
    return await _record(state, thread_id, tool, summary, MUSIC_PATHS, MUSIC_REFRESH, result)


# -- the player (always offered) -------------------------------------------------------


def _now_playing(state) -> dict:
    lib = _lib(state)
    st = music_session.get(state)
    queue = [s for s in st["queue"] if s in lib.songs]
    index = st["index"]
    current = st["queue"][index] if 0 <= index < len(st["queue"]) else None
    position = music_session._position_now(st)
    out: dict[str, Any] = {
        "playing": bool(st["playing"] and current),
        "song": _song_out(lib, current) if current in lib.songs else None,
        "position": round(position),
        "shuffle": st["shuffle"],
        "repeat": st["repeat"],
        "on_device": st.get("speaker_name"),
        "queue_length": len(queue),
    }
    # Only when there is some: a result whose lists are all empty reads to
    # the agent loop as a search that found nothing (agent._empty_ish).
    up_next = [
        {"title": lib.songs[s].get("title"), "artist": lib.songs[s].get("artist")}
        for s in st["queue"][index + 1 : index + 6]
        if s in lib.songs
    ]
    if up_next:
        out["up_next"] = up_next
    if st.get("context") in lib.folders:
        out["from_folder"] = _path(lib, st["context"])
    if not current:
        out["note"] = "Nothing is loaded in the player."
    return out


async def _set(state, changes: dict) -> None:
    await music_session.update(state, None, changes, _lib(state).songs)


async def _start(state, st: dict, changes: dict) -> None:
    """Start sound. A speaker that is playing keeps it; otherwise the
    speaker is cleared and a tab claims it (player.svelte.ts: the last
    speaker first, else one in view). A browser still refuses sound in a
    tab nobody has touched, and the session then reads paused."""
    live = st["speaker"] and st["playing"] and time.time() - st["heartbeat_at"] <= music_session.STALE_SECONDS
    if not live:
        changes = {**changes, "speaker": None, "speaker_name": None}
    await _set(state, {**changes, "playing": True})


async def music_player(state, thread_id, inp) -> dict:
    lib = _lib(state)
    action = str(inp.get("action") or "status")
    st = music_session.get(state)
    queue, index = list(st["queue"]), st["index"]
    seek = st["seek"] + 1
    if action == "status":
        return _now_playing(state)
    if action == "play":
        ids = _live(lib, _songs(lib, inp))
        if not ids:
            raise MusicError(404, "Nothing playable there")
        start = 0
        pick = str(inp.get("start") or "").strip()
        if pick in ids:
            start = ids.index(pick)
        elif pick.isdigit() and 0 < int(pick) <= len(ids):
            start = int(pick) - 1
        if inp.get("shuffle"):
            first = ids[start]
            rest = [s for s in ids if s != first]
            random.shuffle(rest)
            queue, start = [first, *rest], 0
        else:
            queue = ids
        context = _folder(lib, inp["folder"])["id"] if inp.get("folder") else None
        await _start(state, st, {
            "queue": queue, "original": ids, "index": start, "context": context,
            "shuffle": bool(inp.get("shuffle")), "position": 0, "seek": seek,
        })
    elif action in ("pause", "resume"):
        if index < 0:
            raise MusicError(409, "Nothing is loaded in the player")
        if action == "pause":
            await _set(state, {"playing": False, "position": music_session._position_now(st)})
        elif not st["playing"]:
            await _start(state, st, {"position": st["position"], "seek": seek})
    elif action in ("next", "previous"):
        # As the bar's buttons do (lib/music/queue.ts): next wraps; previous
        # restarts a song past its first three seconds, wraps only under
        # repeat all.
        if not queue:
            raise MusicError(409, "The queue is empty")
        if action == "next":
            index = index + 1 if index + 1 < len(queue) else 0
        elif music_session._position_now(st) <= 3:
            index = index - 1 if index > 0 else (len(queue) - 1 if st["repeat"] == "all" else index)
        await _set(state, {"index": index, "position": 0, "seek": seek})
    elif action == "seek":
        await _set(state, {"position": max(0.0, float(inp.get("position") or 0)), "seek": seek})
    elif action == "shuffle":
        on = bool(inp.get("on", True))
        if on:
            head, rest = queue[: index + 1], queue[index + 1 :]
            random.shuffle(rest)
            await _set(state, {"shuffle": True, "original": queue, "queue": head + rest})
        else:
            original = st["original"] or queue
            current = queue[index] if 0 <= index < len(queue) else None
            await _set(state, {"shuffle": False, "queue": original, "index": original.index(current) if current in original else index})
    elif action == "repeat":
        mode = str(inp.get("mode") or "all")
        await _set(state, {"repeat": mode})
    elif action in ("play_next", "add_to_queue"):
        ids = _live(lib, _songs(lib, inp))
        if not ids:
            raise MusicError(404, "Nothing playable there")
        if not queue:
            await _start(state, st, {"queue": ids, "original": ids, "index": 0, "position": 0, "seek": seek})
        elif action == "play_next":
            rest = [s for i, s in enumerate(queue) if i <= index or s not in ids]
            rest[index + 1 : index + 1] = ids
            await _set(state, {"queue": rest, "original": [*st["original"], *[s for s in ids if s not in st["original"]]]})
        else:
            await _set(state, {"queue": [*queue, *ids], "original": [*st["original"], *ids]})
    elif action == "remove_from_queue":
        drop = set(_live(lib, _songs(lib, inp)))
        current = queue[index] if 0 <= index < len(queue) else None
        kept = [s for s in queue if s not in drop or s == current]
        await _set(state, {"queue": kept, "index": kept.index(current) if current in kept else 0})
    elif action == "clear_queue":
        current = queue[index] if 0 <= index < len(queue) else None
        await _set(state, {"queue": [current] if current else [], "original": [current] if current else [], "index": 0 if current else -1})
    else:
        raise MusicError(400, f"Unknown player action: {action}")
    return _now_playing(state)


# -- reading the library ---------------------------------------------------------------


async def music_library(state, thread_id, inp) -> dict:
    lib = _lib(state)
    view = str(inp.get("view") or "overview")
    if view == "overview":
        out = {
            "songs": sum(1 for s in lib.songs.values() if not s.get("trashed")),
            "liked": len(_live(lib, lib.liked)),
            "playlists": [{"id": p["id"], "name": p["name"], "songs": len(_live(lib, p["songs"]))} for p in (lib.playlists[i] for i in lib.playlist_order if i in lib.playlists)],
            "pinned": [_path(lib, f["id"]) for f in lib.folders.values() if f.get("pinned")],
            "folders": [_folder_out(lib, lib.folders[f]) for f in lib.root if f in lib.folders],
            "in_trash": sum(1 for s in lib.songs.values() if s.get("trashed")),
        }
        if not out["songs"]:
            out["note"] = "The music library is empty: nothing has been uploaded or copied into the drop folder yet."
        return out
    if view == "folder":
        folder = _folder(lib, inp.get("folder"))
        songs = _live(lib, folder["songs"])
        liked = _live(lib, folder["liked"])
        out = {
            **_folder_out(lib, folder),
            "liked_part": [{"title": lib.songs[s].get("title"), "number_below": songs.index(s) + 1 if s in songs else None, "id": s} for s in liked],
            "songs": [_song_out(lib, s, i + 1) for i, s in enumerate(songs)],
        }
        if not songs and not folder["children"]:
            out["note"] = "This folder is empty."
        return out
    if view == "playlist":
        p = _playlist(lib, inp.get("playlist"))
        songs = _live(lib, p["songs"])
        out = {"id": p["id"], "name": p["name"], "songs": [_song_out(lib, s, i + 1) for i, s in enumerate(songs)]}
        if not songs:
            out["note"] = "This playlist has no songs yet."
        return out
    if view == "liked":
        songs = _live(lib, lib.liked)
        out = {"songs": [_song_out(lib, s, i + 1) for i, s in enumerate(songs)]}
        if not songs:
            out["note"] = "No song is liked yet."
        return out
    if view == "search":
        query = str(inp.get("query") or "")
        if not query.strip():
            return {"songs": [], "note": "The query is empty."}
        songs = _search(lib, query)
        folders = [f for f in lib.folders.values() if all(w in music_lookup.fold(f["name"]) for w in music_lookup.fold(query).split())]
        out = {"songs": [_song_out(lib, s) for s in songs], "folders": [_path(lib, f["id"]) for f in folders]}
        if not songs and not folders:
            out["note"] = f"Nothing in the library matches {query}."
        return out
    if view == "recent_added":
        songs = sorted((s for s in lib.songs.values() if not s.get("trashed")), key=lambda s: s.get("added", ""), reverse=True)[:50]
        return {"songs": [_song_out(lib, s["id"]) | {"added": s.get("added")} for s in songs]} if songs else {"songs": [], "note": "The library is empty."}
    if view == "offline":
        # What each device keeps offline, and why (MUSIC.md 6).
        held = music_cache.offline(state)
        if not held:
            return {"devices": [], "note": "No device has synced its offline songs yet."}
        return {"devices": held}
    if view == "trash":
        songs = [s for s in lib.songs.values() if s.get("trashed")]
        return {"songs": [_song_out(lib, s["id"]) | {"trashed": s["trashed"].get("at")} for s in songs]} if songs else {"songs": [], "note": "The Music trash is empty."}
    raise MusicError(400, f"Unknown view: {view}")


async def music_history(state, thread_id, inp) -> dict:
    """Plays over a period, counted as MUSIC.md counts a listen: 30 seconds."""
    lib = _lib(state)
    days = max(1, min(int(inp.get("days") or 7), 3650))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    zone = user_tz(state)
    plays = [p for p in history(state).plays(since=since) if p["seconds"] >= 30]
    counts: dict[str, int] = {}
    artists: dict[str, int] = {}
    for p in plays:
        counts[p["song"]] = counts.get(p["song"], 0) + 1
        artist = (lib.songs.get(p["song"]) or {}).get("artist")
        if artist:
            artists[artist] = artists.get(artist, 0) + 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:15]
    out = {
        "days": days,
        "listens": len(plays),
        "minutes": round(sum(p["seconds"] for p in plays) / 60),
        "top_songs": [{"title": lib.songs[s].get("title"), "artist": lib.songs[s].get("artist"), "listens": n} for s, n in top if s in lib.songs],
        "top_artists": [{"artist": a, "listens": n} for a, n in sorted(artists.items(), key=lambda kv: -kv[1])[:10]],
        "last_played": [
            {"title": lib.songs[p["song"]].get("title"), "at": datetime.fromisoformat(p["started_at"]).astimezone(zone).isoformat(timespec="minutes")}
            for p in plays[-10:][::-1]
            if p["song"] in lib.songs
        ],
    }
    if not plays:
        out["note"] = f"Nothing was listened to for 30 seconds or more in the last {days} days."
    return out


async def music_find_cover(state, thread_id, inp) -> dict:
    """Cover candidates from the public catalogues, shown in the chat."""
    lib = _lib(state)
    artist, title, album = inp.get("artist"), inp.get("title"), inp.get("album")
    albums = bool(inp.get("folder"))
    if inp.get("song"):
        song = lib.songs.get(str(inp["song"]))
        if not song:
            raise MusicError(404, "No such song")
        artist, title, album = artist or song.get("artist"), title or song.get("title"), album or song.get("album")
    if inp.get("folder"):
        folder = _folder(lib, inp["folder"])
        album = album or folder["name"]
        if not artist:
            artists = {lib.songs[s].get("artist") for s in folder["songs"] if s in lib.songs} - {None}
            artist = next(iter(artists)) if len(artists) == 1 else None
    found = await music_lookup.search(artist, title, album, albums=albums)
    images, seen = [], set()
    for c in found:
        if c.cover and c.cover not in seen:
            seen.add(c.cover)
            images.append(c)
    images = images[:8]
    if not images:
        return {"shown": 0, "note": f"No covers found for {' '.join(x for x in (artist, album or title) if x) or 'that'}."}
    _offer_image_urls(thread_id, [c.cover for c in images])
    return {
        "shown": len(images),
        "candidates": [{"n": i + 1, "source": c.source, "artist": c.artist, "album": c.album, "title": c.title, "year": c.year} for i, c in enumerate(images)],
        "_gallery": {
            "kind": "cover",
            "query": " ".join(x for x in (artist, album or title) if x),
            "images": [{"url": c.cover, "thumb": c.cover, "origin": c.source} for c in images],
        },
    }


async def _cover_from_url(state, thread_id: str, url: str) -> str:
    """A cover offered in this conversation, downloaded into the vault."""
    if not _image_url_offered(state, thread_id, url):
        raise MusicError(400, "Use a cover music_find_cover offered in this conversation")
    stored = await media_lookup.ingest_cover(state, url, "music-cover", kind="cover")
    return stored["path"]


# -- changing the library ----------------------------------------------------------------


async def music_edit_songs(state, thread_id, inp) -> dict:
    lib = _lib(state)
    ids = _songs(lib, inp)
    fields = {k: inp[k] for k in ("title", "artist", "album", "year", "genre", "track") if k in inp}
    extra: list[str] = []
    if inp.get("cover_url"):
        fields["cover"] = await _cover_from_url(state, thread_id, str(inp["cover_url"]))
        extra.append(fields["cover"])
    elif inp.get("cover_from_folder"):
        folder = _folder(lib, inp["cover_from_folder"])
        if not folder.get("cover"):
            raise MusicError(409, f"{folder['name']} has no picked cover")
        fields["cover"] = folder["cover"]
    elif inp.get("clear_cover"):
        fields["cover"] = None
    if not fields:
        raise MusicError(400, "Nothing to change: give a title, artist, album, year, genre, track or cover")
    if "title" in fields and len(ids) > 1:
        raise MusicError(400, "A title belongs to one song; name one")
    for song_id in ids:
        await music_edit.edit_song(state, song_id, fields)
    names = ", ".join(lib.songs[s].get("title") or s for s in ids[:3]) + (f" and {len(ids) - 3} more" if len(ids) > 3 else "")
    return await _changed(state, thread_id, "music_edit_songs", f"Edited {names}", {"songs": [_song_out(lib, s) for s in ids]}, extra)


async def music_organize(state, thread_id, inp) -> dict:
    lib = _lib(state)
    action = str(inp.get("action") or "")
    ids = _songs(lib, inp)
    if action in ("move", "add"):
        target = _folder(lib, inp.get("to"))
        source = _folder(lib, inp["folder"])["id"] if action == "move" and inp.get("folder") else None
        if action == "move" and source is None:
            raise MusicError(400, "Moving takes songs out of a folder: name the folder they are in")
        index = int(inp["position"]) - 1 if inp.get("position") else None
        await music_edit.move_songs(state, ids, target["id"], source=source, copy=action == "add", index=index)
        verb = "Moved" if action == "move" else "Added"
        summary = f"{verb} {len(ids)} song{'s' if len(ids) != 1 else ''} to {target['name']}"
        result = {"folder": _folder_out(lib, target)}
    elif action == "remove":
        folder = _folder(lib, inp.get("folder"))
        await music_edit.remove_from_folder(state, folder["id"], ids)
        summary = f"Took {len(ids)} song{'s' if len(ids) != 1 else ''} out of {folder['name']}"
        result = {"folder": _folder_out(lib, folder)}
    elif action == "reorder":
        # The named songs go to `position` (1 = top), in the order given.
        folder = _folder(lib, inp.get("folder"))
        part = "liked" if inp.get("liked_part") else "songs"
        order = [s for s in folder[part] if s not in ids]
        at = max(0, min(int(inp.get("position") or 1) - 1, len(order)))
        order[at:at] = ids
        await music_edit.order_folder(state, folder["id"], **{part: order})
        summary = f"Reordered {folder['name']}"
        live = _live(lib, lib.folders[folder["id"]][part])
        result = {"songs": [{"number": i + 1, "title": lib.songs[s].get("title")} for i, s in enumerate(live)]}
    elif action in ("like", "unlike"):
        for song_id in ids:
            await music_edit.set_liked(state, song_id, action == "like")
        summary = f"{'Liked' if action == 'like' else 'Unliked'} {len(ids)} song{'s' if len(ids) != 1 else ''}"
        result = {"songs": [_song_out(lib, s) for s in ids]}
    else:
        raise MusicError(400, "action is move, add, remove, reorder, like or unlike")
    return await _changed(state, thread_id, "music_organize", summary, result)


async def music_folder(state, thread_id, inp) -> dict:
    lib = _lib(state)
    action = str(inp.get("action") or "")
    extra: list[str] = []
    if action == "create":
        parent = _folder(lib, inp["parent"])["id"] if inp.get("parent") else None
        folder = await music_edit.create_folder(state, str(inp.get("name") or ""), parent)
        summary = f"Made the folder {folder['name']}"
    else:
        folder = _folder(lib, inp.get("folder"))
        if action == "rename":
            await music_edit.update_folder(state, folder["id"], {"name": inp.get("name")})
            summary = f"Renamed a folder to {inp.get('name')}"
        elif action == "move":
            parent = _folder(lib, inp["parent"])["id"] if inp.get("parent") else None
            await music_edit.move_folder(state, folder["id"], parent)
            summary = f"Moved {folder['name']} into {lib.folders[parent]['name'] if parent else 'the top level'}"
        elif action == "merge":
            # Every song and subfolder into another folder; the emptied one goes.
            into = _folder(lib, inp.get("into"))
            if into["id"] == folder["id"]:
                raise MusicError(400, "A folder cannot merge into itself")
            await music_edit.move_songs(state, _live(lib, folder["songs"]), into["id"], copy=True)
            for child in list(folder["children"]):
                await music_edit.move_folder(state, child, into["id"])
            await music_edit.delete_folder(state, folder["id"])
            summary = f"Merged {folder['name']} into {into['name']}"
            folder = into
        elif action in ("pin", "unpin"):
            await music_edit.update_folder(state, folder["id"], {"pinned": action == "pin"})
            summary = f"{'Pinned' if action == 'pin' else 'Unpinned'} {folder['name']}"
        elif action == "style":
            fields = {k: inp[k] for k in ("colour", "glyph") if k in inp}
            if not fields:
                raise MusicError(400, "Give a colour (six hex digits) or a glyph")
            await music_edit.update_folder(state, folder["id"], fields)
            summary = f"Restyled {folder['name']}"
        elif action in ("cover", "cover_all"):
            if inp.get("cover_url"):
                path = await _cover_from_url(state, thread_id, str(inp["cover_url"]))
                extra.append(path)
            elif inp.get("cover_from_song"):
                path = lib.songs[_songs(lib, {"songs": [inp["cover_from_song"]]})[0]].get("cover")
                if not path:
                    raise MusicError(409, "That song has no cover")
            elif inp.get("clear_cover"):
                path = None
            else:
                raise MusicError(400, "Give cover_url (from music_find_cover), cover_from_song or clear_cover")
            if action == "cover":
                await music_edit.update_folder(state, folder["id"], {"cover": path})
                summary = f"Set the cover of {folder['name']}"
            else:
                await music_edit.set_folder_covers(state, folder["id"], path)
                if not folder.get("cover") and path:
                    await music_edit.update_folder(state, folder["id"], {"cover": path})
                summary = f"Gave every song in {folder['name']} one cover"
        else:
            raise MusicError(400, "action is create, rename, move, merge, pin, unpin, style, cover or cover_all")
    folder = lib.folders.get(folder["id"], folder)
    return await _changed(state, thread_id, "music_folder", summary, {"folder": _folder_out(lib, folder)}, extra)


async def music_playlist(state, thread_id, inp) -> dict:
    lib = _lib(state)
    action = str(inp.get("action") or "")
    extra: list[str] = []
    if action == "create":
        ids = _songs(lib, inp) if any(inp.get(k) for k in ("songs", "folder", "liked", "query")) else []
        p = await music_edit.create_playlist(state, str(inp.get("name") or ""), _live(lib, ids))
        summary = f"Made the playlist {p['name']}"
    else:
        p = _playlist(lib, inp.get("playlist"))
        if action == "rename":
            await music_edit.update_playlist(state, p["id"], {"name": inp.get("name")})
            summary = f"Renamed a playlist to {inp.get('name')}"
        elif action == "add":
            ids = _songs(lib, {k: v for k, v in inp.items() if k != "playlist"})
            index = int(inp["position"]) - 1 if inp.get("position") else None
            await music_edit.playlist_add(state, p["id"], _live(lib, ids), index)
            summary = f"Added {len(ids)} song{'s' if len(ids) != 1 else ''} to {p['name']}"
        elif action == "remove":
            ids = _songs(lib, inp)
            await music_edit.playlist_remove(state, p["id"], ids)
            summary = f"Took {len(ids)} song{'s' if len(ids) != 1 else ''} out of {p['name']}"
        elif action == "reorder":
            ids = _songs(lib, inp)
            order = [s for s in p["songs"] if s not in ids]
            at = max(0, min(int(inp.get("position") or 1) - 1, len(order)))
            order[at:at] = ids
            await music_edit.update_playlist(state, p["id"], {"songs": order})
            summary = f"Reordered {p['name']}"
        elif action in ("cover", "background"):
            if inp.get("cover_url"):
                path = await _cover_from_url(state, thread_id, str(inp["cover_url"]))
                extra.append(path)
            elif inp.get("from_song"):
                path = lib.songs[_songs(lib, {"songs": [inp["from_song"]]})[0]].get("cover")
            else:
                path = None
            fields: dict[str, Any] = {action: path}
            for k in ("blur", "dim"):
                if k in inp:
                    fields[k] = inp[k]
            await music_edit.update_playlist(state, p["id"], fields)
            summary = f"Set the {action} of {p['name']}"
        elif action == "look":
            fields = {k: inp[k] for k in ("blur", "dim") if k in inp}
            await music_edit.update_playlist(state, p["id"], fields)
            summary = f"Adjusted the background of {p['name']}"
        elif action == "delete":
            await music_edit.delete_playlist(state, p["id"])
            return await _changed(state, thread_id, "music_playlist", f"Deleted the playlist {p['name']}", {"deleted": p["name"]})
        else:
            raise MusicError(400, "action is create, rename, add, remove, reorder, cover, background, look or delete")
    p = lib.playlists.get(p["id"], p)
    songs = [lib.songs[s].get("title") for s in _live(lib, p["songs"])]
    out: dict[str, Any] = {"id": p["id"], "name": p["name"], "song_count": len(songs)}
    if songs:  # an empty list alone would read as nothing found (agent._empty_ish)
        out["songs"] = songs
    return await _changed(state, thread_id, "music_playlist", summary, out, extra)


async def music_delete(state, thread_id, inp) -> dict:
    """Asks first (mode confirmed). Songs and folders go to the Music trash
    and can be undone; emptying the trash deletes audio for good."""
    lib = _lib(state)
    what = str(inp.get("what") or "songs")
    if what == "songs":
        ids = _songs(lib, inp)
        await music_edit.trash_songs(state, ids)
        return await _changed(state, thread_id, "music_delete", f"Moved {len(ids)} song{'s' if len(ids) != 1 else ''} to the Music trash", {"trashed": len(ids)})
    if what == "folder":
        folder = _folder(lib, inp.get("folder"))
        result = await music_edit.delete_folder(state, folder["id"])
        return await _changed(state, thread_id, "music_delete", f"Deleted the folder {folder['name']}", {"folders": len(result["folders"]), "songs_to_trash": len(result["trashed"])})
    if what == "empty_trash":
        gone = await music_edit.empty_trash(state)
        # The records go in this commit; the audio is gone for good, so this
        # is not undoable.
        return await _record(state, thread_id, "music_delete", f"Emptied the Music trash ({len(gone)} songs)", MUSIC_PATHS, MUSIC_REFRESH, {"deleted": len(gone)}, undoable=False)
    raise MusicError(400, "what is songs, folder or empty_trash")


async def music_export(state, thread_id, inp) -> dict:
    """A download link for the original files: one song as itself, several
    as a zip, kept for a day."""
    lib = _lib(state)
    ids = _live(lib, _songs(lib, inp))
    if not ids:
        raise MusicError(404, "No songs to export")
    if len(ids) == 1:
        return {"link": f"/api/music/download/{ids[0]}", "songs": 1, "note": "Give the owner this link as a markdown link; it downloads the original file."}
    export_id, count = await exports.make_zip(lib, ids)
    if not count:
        raise MusicError(404, "None of those songs' audio is on the server")
    return {"link": f"/api/music/exports/{export_id}", "songs": count, "note": "Give the owner this link as a markdown link; the zip lasts a day."}


async def music_fill_tool(state, thread_id, inp) -> dict:
    """The fill-in pass on request (music_fill.py): run it with the model on
    songs it left alone, see what it did, accept or dismiss its close calls."""
    lib = _lib(state)
    action = str(inp.get("action") or "status")
    named = any(inp.get(k) not in (None, "", [], False) for k in ("songs", "numbers", "folder", "playlist", "liked", "query"))
    if action == "status":
        out = music_fill.overview(state)
        if not out["suggestions"]:
            out["note"] = "No close calls are waiting for the owner."
        return out
    if action == "run":
        ids = _live(lib, _songs(lib, inp)) if named else [s for s, song in lib.songs.items() if not song.get("trashed")]
        bk = music_fill.book(state)
        again = bool(inp.get("again"))
        pick = [s for s in ids if again or bk.state_of(s) not in (music_fill.DONE, music_fill.SUGGESTED)]
        if not pick:
            return {"queued": 0, "note": "Every one of those songs is filled in or has a close call waiting; again: true looks them up anew."}
        music_fill.soon(state, pick, ai=True, force=True, delay=0)
        return {
            "queued": len(pick),
            "note": "Running in the background. What is sure applies at once, undoable from OMNIA history; close calls go to the review tray.",
        }
    if action == "accept":
        ids = _songs(lib, inp) if named else None
        changed, record = await music_fill.accept(state, ids, thread_id=thread_id)
        out: dict[str, Any] = {"accepted": len(changed), "songs": [_song_out(lib, s) for s in changed]}
        if not changed:
            out["note"] = "No close call was waiting for those songs."
        if record:
            out["_action"] = {k: record.get(k) for k in ("id", "tool", "summary", "paths", "refresh", "commit", "created_at", "undoable", "navigate")}
            out["_action"]["close_tabs"] = None
        return out
    if action == "dismiss":
        ids = _songs(lib, inp) if named else None
        return {"dismissed": music_fill.dismiss(state, ids)}
    raise MusicError(400, "action is status, run, accept or dismiss")


# -- registry ---------------------------------------------------------------------------

SONGS = {
    "songs": {"type": "array", "items": {"type": "string"}, "description": "Song ids."},
    "numbers": {"description": "Song numbers in the folder, playlist or Liked named alongside: 3, [3,4], or '3-6, 8'."},
    "folder": {"type": "string", "description": "A folder by id, name or path ('Rap/2019')."},
    "liked_part": {"type": "boolean", "description": "Count numbers in the folder's liked part instead of its regular list."},
    "playlist": {"type": "string", "description": "A playlist by id or name."},
    "liked": {"type": "boolean", "description": "The songs in Liked."},
    "query": {"type": "string", "description": "Find songs by title, artist or album."},
}

MUSIC_PLAYER = _tool(
    "music_player",
    "The music player, shared by every device: what is playing (action status), and play, pause, resume, next, previous, seek (position in seconds), shuffle (on), repeat (mode off/all/one), play_next, add_to_queue, remove_from_queue, clear_queue. To play, name songs by id, by numbers in a folder/playlist/Liked, a whole folder, playlist or Liked, or a query; start picks the first song (a number or id). A device that has not been touched cannot start sound by itself.",
    {
        "action": {"type": "string", "enum": ["status", "play", "pause", "resume", "next", "previous", "seek", "shuffle", "repeat", "play_next", "add_to_queue", "remove_from_queue", "clear_queue"]},
        **SONGS,
        "start": {"description": "The song to start from: its number or id."},
        "shuffle": {"type": "boolean"},
        "position": {"type": "number"},
        "on": {"type": "boolean"},
        "mode": {"type": "string", "enum": ["off", "all", "one"]},
    },
    ["action"],
    music_player,
    mode="direct",
)

MUSIC_TOOLS = [
    MUSIC_PLAYER,
    _tool(
        "music_library",
        "Read the music library. view overview (folders, playlists, counts), folder (its numbered songs, liked part and subfolders), playlist, liked, search (query), recent_added, trash, or offline (what each device keeps offline and why: the last 100 it played, or earned by listening). Song numbers here are the ones the owner sees.",
        {"view": {"type": "string", "enum": ["overview", "folder", "playlist", "liked", "search", "recent_added", "trash", "offline"]}, "folder": SONGS["folder"], "playlist": SONGS["playlist"], "query": SONGS["query"]},
        [],
        music_library,
    ),
    _tool(
        "music_history",
        "What the owner listened to over the last `days` (default 7): top songs and artists, minutes, the latest plays. A listen is 30 seconds or more of one play.",
        {"days": {"type": "integer"}},
        [],
        music_history,
    ),
    _tool(
        "music_find_cover",
        "Search iTunes, Deezer and the Cover Art Archive for covers and show them in the chat: for a song (song id, or artist and title) or for a folder as an album (folder, optional artist). Then set one with music_edit_songs or music_folder (cover_url).",
        {"song": {"type": "string"}, "folder": SONGS["folder"], "artist": {"type": "string"}, "title": {"type": "string"}, "album": {"type": "string"}},
        [],
        music_find_cover,
    ),
    _tool(
        "music_edit_songs",
        "Change songs' details (title for one song; artist, album, year, genre, track for one or many) or cover: cover_url (one music_find_cover offered), cover_from_folder (a folder's picked cover) or clear_cover. Typed details are kept from the automatic fill-in from then on. Undoable.",
        {**SONGS, "title": {"type": "string"}, "artist": {"type": "string"}, "album": {"type": "string"}, "year": {"type": "integer"}, "genre": {"type": "string"}, "track": {"type": "integer"}, "cover_url": {"type": "string"}, "cover_from_folder": {"type": "string"}, "clear_cover": {"type": "boolean"}},
        [],
        music_edit_songs,
        mode="direct",
    ),
    _tool(
        "music_organize",
        "Organise songs: move (out of `folder` into `to`), add (into `to` as well; a song can be in several folders), remove (from `folder`; a song in no folder goes to Unsorted), reorder (the named songs to `position` in `folder`, liked_part for the liked part), like, unlike. Name songs by numbers in the folder, e.g. 'send songs 3-6 to Rap': action move, folder <current>, numbers '3-6', to 'Rap'. Undoable.",
        {"action": {"type": "string", "enum": ["move", "add", "remove", "reorder", "like", "unlike"]}, **SONGS, "to": {"type": "string", "description": "The folder songs go to."}, "position": {"type": "integer", "description": "1 = the top."}},
        ["action"],
        music_organize,
        mode="direct",
    ),
    _tool(
        "music_folder",
        "Folders: create (name, parent), rename (name), move (into parent, empty for the top level), merge (into: songs and subfolders move, the folder goes), pin / unpin (pinned folders show at the top), style (colour as six hex digits, glyph one of note headphones mic vinyl heart star moon flame cloud bolt), cover (the folder's picked cover) or cover_all (every song in it to one picture) from cover_url, cover_from_song or clear_cover. Undoable.",
        {"action": {"type": "string", "enum": ["create", "rename", "move", "merge", "pin", "unpin", "style", "cover", "cover_all"]}, "folder": SONGS["folder"], "name": {"type": "string"}, "parent": {"type": "string"}, "into": {"type": "string"}, "colour": {"type": "string"}, "glyph": {"type": "string"}, "cover_url": {"type": "string"}, "cover_from_song": {"type": "string"}, "clear_cover": {"type": "boolean"}},
        ["action"],
        music_folder,
        mode="direct",
    ),
    _tool(
        "music_playlist",
        "Playlists (hand-made collections drawn from any folders): create (name, optionally songs), rename, add (songs, optional position), remove, reorder (songs to position), cover or background (cover_url, from_song, or neither to clear; blur and dim 0-100), look (blur, dim), delete. Undoable.",
        {"action": {"type": "string", "enum": ["create", "rename", "add", "remove", "reorder", "cover", "background", "look", "delete"]}, **SONGS, "name": {"type": "string"}, "position": {"type": "integer"}, "cover_url": {"type": "string"}, "from_song": {"type": "string"}, "blur": {"type": "integer"}, "dim": {"type": "integer"}},
        ["action"],
        music_playlist,
        mode="direct",
    ),
    _tool(
        "music_export",
        "A download link for the original files of the named songs: one song as itself, several as a zip that lasts a day. Give the owner the link.",
        {**SONGS},
        [],
        music_export,
        mode="direct",
    ),
    _tool(
        "music_fill",
        "The fill-in pass, which looks up songs' missing details and covers after uploads: status (what it did, close calls waiting for the owner), run (with the model, on songs named or the whole library; songs it already filled are skipped unless again), accept or dismiss close calls (songs named, or all). Sure fills apply with an Undo; close calls wait in the review tray.",
        {"action": {"type": "string", "enum": ["status", "run", "accept", "dismiss"]}, **SONGS, "again": {"type": "boolean", "description": "Look up songs already filled in too."}},
        ["action"],
        music_fill_tool,
        mode="direct",
    ),
    _tool(
        "music_delete",
        "Delete music, after the owner confirms: what songs (to the Music trash, undoable), folder (it and its subfolders; songs in no other folder go to the trash), or empty_trash (deletes the audio for good, not undoable).",
        {"what": {"type": "string", "enum": ["songs", "folder", "empty_trash"]}, **SONGS},
        ["what"],
        music_delete,
        mode="confirmed",
    ),
]

MUSIC_DOMAIN_TOOLS = frozenset(t.name for t, _ in MUSIC_TOOLS) - {"music_player"}
