"""Music, Deploy 5: OMNIA's music tools, their Undo, the player and exports."""
import asyncio
import io
import json
import time
import zipfile

import pytest

from app import media_lookup, music, music_edit, music_export, music_lookup, music_session
from app.api import music as music_api
from app.music import MusicError
from app.overseer import music_tools
from app.overseer.actions import confirmation_card
from app.overseer.agent import Overseer
from app.overseer.provider import FakeProvider
from app.overseer.tools import _is_taint_sink, execute_tool

from conftest import make_client
from test_music import PNG, folder_named, inbox, make_wav, scan_twice
from test_recipes_omnia import calls, done, outputs


def run(coro):
    return asyncio.run(coro)


def tool(state, name, inp, thread="t"):
    return json.loads(run(execute_tool(state, thread, name, inp)))


def seed(state):
    """Rap/a, Rap/b, Rap/c and Pop/d."""
    root = inbox(state)
    for i, name in enumerate("abc", 1):
        make_wav(root / "Rap" / f"{name}.wav", seed=i, title=name.upper(), artist="Lil Uzi", track=i)
    make_wav(root / "Pop" / "d.wav", seed=9, title="D")
    scan_twice(state)
    lib = music.library(state)
    return lib, folder_named(lib, "Rap"), folder_named(lib, "Pop")


def titles(lib, ids):
    return [lib.songs[s]["title"] for s in ids]


async def omnia(state, *script, route="/music"):
    provider = FakeProvider([*script, done()])
    result = await Overseer(provider, state).chat("do it", ui_context={"route": route})
    return provider, result


# -- naming songs and folders ------------------------------------------------------


def test_song_numbers():
    assert music_tools._numbers("3-6, 8") == [3, 4, 5, 6, 8]
    assert music_tools._numbers([1, "4-2"]) == [1, 4, 3, 2]
    assert music_tools._numbers(5) == [5]
    with pytest.raises(MusicError):
        music_tools._numbers("three")


def test_folders_by_id_name_or_path(state):
    lib, rap, pop = seed(state)
    a = run(music_edit.create_folder(state, "2019", rap["id"]))
    run(music_edit.create_folder(state, "2019", pop["id"]))
    assert music_tools._folder(lib, "rap")["id"] == rap["id"]
    assert music_tools._folder(lib, "Rap/2019")["id"] == a["id"]
    assert music_tools._folder(lib, a["id"])["id"] == a["id"]
    with pytest.raises(MusicError) as err:
        music_tools._folder(lib, "2019")
    assert err.value.status == 409 and "Rap / 2019" in str(err.value.detail)
    with pytest.raises(MusicError):
        music_tools._folder(lib, "Jazz")


def test_numbers_count_what_the_owner_sees(state):
    lib, rap, _ = seed(state)
    a, b, c = rap["songs"]
    run(music_edit.trash_songs(state, [a]))
    # The trashed song is not shown, so "song 1" is now B.
    assert music_tools._songs(lib, {"folder": "Rap", "numbers": "1"}) == [b]
    run(music_edit.set_liked(state, c, True))
    assert music_tools._songs(lib, {"folder": "Rap", "liked_part": True, "numbers": 1}) == [c]
    with pytest.raises(MusicError) as err:
        music_tools._songs(lib, {"folder": "Rap", "numbers": "3"})
    assert "holds 2" in str(err.value.detail)


# -- changes, recorded and undone ---------------------------------------------------


def test_send_songs_3_6_style_move_then_undo(acting_state):
    state = acting_state
    lib, rap, pop = seed(state)
    a, b, c = rap["songs"]
    [d] = pop["songs"]

    async def scenario():
        _provider, result = await omnia(
            state, calls(("music_organize", {"action": "move", "folder": "Rap", "numbers": "2-3", "to": "Pop"}))
        )
        assert all(item["ok"] for item in result["trace"]), result["trace"]
        assert lib.folders[rap["id"]]["songs"] == [a]
        assert lib.folders[pop["id"]]["songs"] == [d, b, c]
        [action] = result["actions"]
        undone = await state.actions.undo(action["id"], result["session_id"])
        return undone

    undone = run(scenario())
    assert undone["ok"] and not undone["skipped"]
    # The library in memory followed the revert.
    lib = music.library(state)
    assert lib.folders[rap["id"]]["songs"] == [a, b, c]
    assert lib.folders[pop["id"]]["songs"] == [d]


def test_music_tools_load_only_in_music(acting_state):
    seed(acting_state)
    _provider, result = run(omnia(acting_state, calls(("music_library", {"view": "overview"})), route="/notes"))
    assert not result["trace"][0]["ok"]
    provider, result = run(omnia(acting_state, calls(("music_library", {"view": "overview"}))))
    assert result["trace"][0]["ok"]
    assert "The user is in Music" in provider.systems[0]


def test_folder_actions_and_merge(acting_state):
    state = acting_state
    lib, rap, pop = seed(state)
    out = tool(state, "music_folder", {"action": "create", "name": "Old", "parent": "Rap"})
    assert out["folder"]["path"] == "Rap / Old"
    tool(state, "music_folder", {"action": "style", "folder": "Rap/Old", "colour": "#e85d75", "glyph": "moon"})
    old = folder_named(lib, "Old", rap["id"])
    assert old["glyph"] == "moon"
    tool(state, "music_folder", {"action": "pin", "folder": "Pop"})
    assert lib.folders[pop["id"]]["pinned"]
    d = pop["songs"][0]
    tool(state, "music_folder", {"action": "merge", "folder": "Pop", "into": "Rap"})
    assert pop["id"] not in lib.folders
    assert d in lib.folders[rap["id"]]["songs"] and not lib.songs[d].get("trashed")


def test_reorder_and_like(acting_state):
    state = acting_state
    lib, rap, _ = seed(state)
    a, b, c = rap["songs"]
    out = tool(state, "music_organize", {"action": "reorder", "folder": "Rap", "numbers": "3", "position": 1})
    assert [s["title"] for s in out["songs"]] == ["C", "A", "B"]
    tool(state, "music_organize", {"action": "like", "folder": "Rap", "numbers": "1-2"})
    assert set(lib.liked) == {c, a}


def test_playlist_from_numbers(acting_state):
    state = acting_state
    lib, rap, _ = seed(state)
    out = tool(state, "music_playlist", {"action": "create", "name": "Night", "folder": "Rap", "numbers": "1, 3"})
    assert out["songs"] == ["A", "C"]
    out = tool(state, "music_playlist", {"action": "add", "playlist": "night", "query": "D"})
    assert out["songs"] == ["A", "C", "D"]
    tool(state, "music_playlist", {"action": "look", "playlist": "Night", "blur": 30, "dim": 140})
    p = next(iter(lib.playlists.values()))
    assert p["blur"] == 30 and p["dim"] == 100


def test_edit_songs_keeps_one_title_per_song(acting_state):
    state = acting_state
    lib, rap, _ = seed(state)
    out = tool(state, "music_edit_songs", {"folder": "Rap", "artist": "Lil Uzi Vert", "year": 2017})
    assert {s["artist"] for s in out["songs"]} == {"Lil Uzi Vert"}
    assert "artist" in lib.songs[rap["songs"][0]]["manual"]
    out = tool(state, "music_edit_songs", {"folder": "Rap", "title": "Same"})
    assert "one song" in out["error"]


# -- covers ---------------------------------------------------------------------------


def test_cover_search_offers_and_only_offered_covers_are_used(acting_state, monkeypatch):
    state = acting_state
    lib, rap, _ = seed(state)
    a = rap["songs"][0]
    seen = {}

    async def search(artist, title, album=None, *, albums=False):
        seen.update(artist=artist, title=title, albums=albums)
        return [
            music_lookup.Candidate("itunes", "A", "Lil Uzi Vert", "Luv Is Rage", 2016, "Rap", "https://img.example/a.jpg"),
            music_lookup.Candidate("deezer", "A", "Lil Uzi Vert", "Luv Is Rage", None, None, "https://img.example/a.jpg"),
            music_lookup.Candidate("musicbrainz", "A", "Lil Uzi Vert", "Other", 2016, None, None),
        ]

    async def fetch(url):
        return PNG, "image/png"

    monkeypatch.setattr(music_lookup, "search", search)
    monkeypatch.setattr(media_lookup, "fetch_image_bytes", fetch)
    out = tool(state, "music_find_cover", {"song": a})
    assert seen == {"artist": "Lil Uzi", "title": "A", "albums": False}
    assert out["shown"] == 1 and out["_gallery"]["kind"] == "cover"

    refused = tool(state, "music_edit_songs", {"songs": [a], "cover_url": "https://evil.example/x.jpg"})
    assert "offered" in refused["error"]
    tool(state, "music_edit_songs", {"songs": [a], "cover_url": "https://img.example/a.jpg"})
    assert lib.songs[a]["cover"].startswith("attachments/")

    # A folder: searched as an album by its one artist; then every song at once.
    out = tool(state, "music_find_cover", {"folder": "Rap"})
    assert seen == {"artist": "Lil Uzi", "title": None, "albums": True}
    tool(state, "music_folder", {"action": "cover_all", "folder": "Rap", "cover_url": "https://img.example/a.jpg"})
    cover = lib.folders[rap["id"]]["cover"]
    assert cover and all(lib.songs[s]["cover"] == cover for s in rap["songs"])


def test_the_model_sees_the_numbered_covers_and_their_albums(acting_state, monkeypatch):
    seed(acting_state)

    async def search(artist, title, album=None, *, albums=False):
        return [music_lookup.Candidate("deezer", None, "Lil Uzi Vert", "Eternal Atake", None, None, "https://img.example/e.jpg")]

    monkeypatch.setattr(music_lookup, "search", search)
    provider, result = run(omnia(acting_state, calls(("music_find_cover", {"folder": "Rap"}))))
    [(name, seen)] = outputs(provider, result)
    assert name == "music_find_cover"
    assert "1: https://img.example/e.jpg" in seen["note"]
    assert seen["candidates"][0]["album"] == "Eternal Atake"


def test_no_covers_says_so(state, monkeypatch):
    seed(state)

    async def nothing(*args, **kwargs):
        return []

    monkeypatch.setattr(music_lookup, "search", nothing)
    out = tool(state, "music_find_cover", {"artist": "Nobody", "title": "Nothing"})
    assert out["shown"] == 0 and "No covers" in out["note"]


# -- the player --------------------------------------------------------------------------


def test_play_by_number_hands_the_sound_to_a_tab(state):
    lib, rap, _ = seed(state)
    a, b, c = rap["songs"]
    run(music_session.update(state, None, {"queue": [a], "index": 0, "speaker": "old:tab", "playing": False}, lib.songs))
    out = tool(state, "music_player", {"action": "play", "folder": "Rap", "start": 2})
    st = music_session.get(state)
    assert st["queue"] == [a, b, c] and st["index"] == 1 and st["playing"]
    assert st["context"] == rap["id"]
    # Nobody was playing: the old speaker is let go, and a tab claims it.
    assert st["speaker"] is None
    assert out["song"]["title"] == "B" and out["from_folder"] == "Rap"


def test_a_live_speaker_keeps_the_sound(state):
    lib, rap, _ = seed(state)
    tool(state, "music_player", {"action": "play", "folder": "Rap"})
    run(music_session.update(state, None, {"speaker": "laptop:1", "speaker_name": "Laptop"}, lib.songs))
    out = tool(state, "music_player", {"action": "next"})
    st = music_session.get(state)
    assert st["speaker"] == "laptop:1" and st["index"] == 1
    assert out["on_device"] == "Laptop"
    tool(state, "music_player", {"action": "pause"})
    assert not music_session.get(state)["playing"]
    tool(state, "music_player", {"action": "resume"})
    # It was paused, so the old speaker is asked to claim it again.
    assert music_session.get(state)["speaker"] is None


def test_queue_actions(state):
    lib, rap, pop = seed(state)
    a, b, c = rap["songs"]
    [d] = pop["songs"]
    tool(state, "music_player", {"action": "play", "songs": [a, b]})
    tool(state, "music_player", {"action": "play_next", "songs": [d]})
    assert music_session.get(state)["queue"] == [a, d, b]
    tool(state, "music_player", {"action": "add_to_queue", "songs": [c]})
    assert music_session.get(state)["queue"] == [a, d, b, c]
    tool(state, "music_player", {"action": "remove_from_queue", "songs": [b]})
    assert music_session.get(state)["queue"] == [a, d, c]
    tool(state, "music_player", {"action": "clear_queue"})
    assert music_session.get(state)["queue"] == [a]
    out = tool(state, "music_player", {"action": "repeat", "mode": "one"})
    assert out["repeat"] == "one"


def test_status_with_nothing_loaded_says_so(state):
    out = tool(state, "music_player", {"action": "status"})
    assert not out["playing"] and "Nothing" in out["note"]


# -- reading ----------------------------------------------------------------------------------


def test_library_views(state):
    out = tool(state, "music_library", {"view": "overview"})
    assert "empty" in out["note"]
    lib, rap, _ = seed(state)
    out = tool(state, "music_library", {"view": "folder", "folder": "Rap"})
    assert [(s["number"], s["title"]) for s in out["songs"]] == [(1, "A"), (2, "B"), (3, "C")]
    out = tool(state, "music_library", {"view": "search", "query": "lil uzi"})
    assert len(out["songs"]) == 3
    out = tool(state, "music_library", {"view": "search", "query": "zzz"})
    assert "Nothing" in out["note"]
    assert "empty" in tool(state, "music_library", {"view": "trash"})["note"]


def test_history_counts_listens(state):
    from app.music_history import history

    lib, rap, _ = seed(state)
    a, b, _c = rap["songs"]
    for seconds in (40, 31, 5):
        history(state).record(a, "laptop", seconds, 60, "finished", False, rap["id"])
    history(state).record(b, "laptop", 90, 90, "finished", False, rap["id"])
    out = tool(state, "music_history", {"days": 7})
    assert out["listens"] == 3
    assert out["top_songs"][0] == {"title": "A", "artist": "Lil Uzi", "listens": 2}
    assert out["top_artists"] == [{"artist": "Lil Uzi", "listens": 3}]


# -- export and delete ----------------------------------------------------------------------------


def test_export_one_song_or_a_zip(state):
    lib, rap, _ = seed(state)
    a = rap["songs"][0]
    out = tool(state, "music_export", {"songs": [a]})
    assert out["link"] == f"/api/music/download/{a}"
    out = tool(state, "music_export", {"folder": "Rap"})
    assert out["songs"] == 3 and out["link"].startswith("/api/music/exports/")
    client = make_client(state, music_api.router)
    res = client.get(out["link"])
    assert res.status_code == 200 and res.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(res.content)).namelist()
    assert sorted(names) == ["a.wav", "b.wav", "c.wav"]
    assert client.get("/api/music/exports/" + "0" * 32).status_code == 404
    assert client.get("/api/music/exports/..%2F..%2Fx").status_code == 404


def test_old_exports_are_cleared(state):
    lib, rap, _ = seed(state)
    export_id, _count = run(music_export.make_zip(lib, rap["songs"]))
    path = music_export.path_for(lib, export_id)
    assert path is not None
    music_export.clear_old(lib, now=time.time() + music_export.TTL + 60)
    assert not path.exists()


def test_delete_asks_and_its_card_says_what_goes():
    summary, _ = confirmation_card("music_delete", {"what": "songs", "folder": "Rap", "numbers": "3-6"})
    assert summary == "Move songs 3-6 of “Rap” to the Music trash?"
    summary, details = confirmation_card("music_delete", {"what": "empty_trash"})
    assert summary == "Empty the Music trash?" and "cannot be undone" in details[0]
    summary, _ = confirmation_card("music_delete", {"what": "folder", "folder": "Pop"})
    assert "Pop" in summary


def test_delete_songs_then_empty_the_trash(acting_state):
    state = acting_state
    lib, rap, _ = seed(state)
    a = rap["songs"][0]
    # Through the registry it waits for the owner's yes.
    held = tool(state, "music_delete", {"what": "songs", "songs": [a]})
    assert not lib.songs[a].get("trashed"), held
    run(music_tools.music_delete(state, "t", {"what": "songs", "songs": [a]}))
    assert lib.songs[a]["trashed"]
    out = run(music_tools.music_delete(state, "t", {"what": "empty_trash"}))
    assert out["deleted"] == 1 and a not in lib.songs


def test_bulk_folder_changes_are_taint_sinks():
    assert _is_taint_sink("music_folder", {"action": "merge"})
    assert _is_taint_sink("music_folder", {"action": "cover_all"})
    assert _is_taint_sink("music_folder", {"action": "move"})
    assert not _is_taint_sink("music_folder", {"action": "rename"})
    assert _is_taint_sink("music_delete", {"what": "songs"})
    assert not _is_taint_sink("music_organize", {"action": "move"})


def test_skips_follow_the_bar(state):
    lib, rap, _ = seed(state)
    tool(state, "music_player", {"action": "play", "folder": "Rap", "start": 3})
    tool(state, "music_player", {"action": "next"})
    assert music_session.get(state)["index"] == 0  # next wraps
    tool(state, "music_player", {"action": "previous"})
    assert music_session.get(state)["index"] == 0  # no wrap without repeat all
    tool(state, "music_player", {"action": "repeat", "mode": "all"})
    tool(state, "music_player", {"action": "previous"})
    assert music_session.get(state)["index"] == 2
    tool(state, "music_player", {"action": "seek", "position": 40})
    tool(state, "music_player", {"action": "previous"})
    st = music_session.get(state)
    assert st["index"] == 2 and st["position"] == 0  # past 3 s: the same song again


def test_results_that_did_something_never_read_as_empty(acting_state):
    from app.overseer.agent import _empty_ish

    state = acting_state
    lib, rap, _ = seed(state)
    assert not _empty_ish(tool(state, "music_player", {"action": "status"}))
    tool(state, "music_player", {"action": "play", "folder": "Rap", "start": 3})
    assert not _empty_ish(tool(state, "music_player", {"action": "status"}))  # the last song: nothing up next
    assert not _empty_ish(tool(state, "music_playlist", {"action": "create", "name": "Empty for now"}))
