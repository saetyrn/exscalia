"""Music, Deploy 5b: the fill-in pass, its close calls, the sweep and settings."""
import asyncio
import json
import zlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app import media_lookup, music, music_edit, music_fill, music_lookup
from app.api import meta as meta_api
from app.api import music as music_api
from app.music_lookup import Candidate
from app.overseer.provider import FakeProvider, ProviderReply
from app.overseer.tools import execute_tool

from conftest import make_client
from test_music import PNG, folder_named, inbox, make_wav, scan_twice


def run(coro):
    return asyncio.run(coro)


XO = Candidate("itunes", "XO TOUR Llif3", "Lil Uzi Vert", "Luv Is Rage 2", 2017, "Hip-Hop/Rap", "https://img.example/lir2.jpg")
XO_DELUXE = Candidate("deezer", "XO Tour Llif3", "Lil Uzi Vert", "Luv Is Rage 2 (Deluxe)", None, None, "https://img.example/deluxe.jpg")


class Catalogue:
    """Stands in for music_lookup.search: answers by folded title."""

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.calls = []

    async def __call__(self, artist, title, album=None, *, albums=False):
        self.calls.append((artist, title))
        return list(self.answers.get(music_lookup.fold(title), []))


@pytest.fixture
def catalogue(monkeypatch):
    cat = Catalogue()
    monkeypatch.setattr(music_lookup, "search", cat)

    async def fetch(url):
        return PNG, "image/png"

    monkeypatch.setattr(media_lookup, "fetch_image_bytes", fetch)
    return cat


def model(monkeypatch, *answers):
    """A configured model whose replies are scripted JSON objects."""
    provider = FakeProvider([ProviderReply(text=json.dumps(a), stop_reason="end_turn") for a in answers])
    monkeypatch.setattr(music_fill, "effective_ai", lambda settings, config: ("anthropic", "key", "claude-opus-5-5"))
    monkeypatch.setattr(music_fill, "effective_music_model", lambda settings, config, job: "claude-haiku-5-5")
    monkeypatch.setattr(music_fill, "build_provider", lambda *a, **k: provider)
    return provider


def add(state, folder, *names, **tags):
    root = inbox(state)
    for name in names:
        make_wav(root / folder / name, seed=zlib.crc32(f"{folder}/{name}".encode()) % 30000, **tags)
    scan_twice(state)
    lib = music.library(state)
    return lib, folder_named(lib, folder)


# -- what may change ----------------------------------------------------------------------


def test_a_file_name_becomes_the_song_and_undo_takes_it_back(acting_state, catalogue):
    state = acting_state
    catalogue.answers = {"xo tour llif3": [XO, XO_DELUXE]}
    lib, internet = add(state, "Internet", "lil uzi vert - xo tour llif3 (official audio) [320kbps].wav")
    [song_id] = internet["songs"]
    assert lib.songs[song_id]["named_from_file"]

    report = run(music_fill.fill(state, [song_id]))
    song = lib.songs[song_id]
    assert report["filled"] == 1
    assert (song["title"], song["artist"], song["album"], song["year"]) == ("XO TOUR Llif3", "Lil Uzi Vert", "Luv Is Rage 2", 2017)
    assert song["genre"] == "Hip-Hop/Rap" and song["cover"].startswith("attachments/")
    assert catalogue.calls == [("lil uzi vert", "xo tour llif3")]
    # One OMNIA action, applied without review.
    [action] = state.actions.list(limit=5)
    assert action.get("auto_applied") is True
    assert action["thread_id"] == music_fill.THREAD and action["summary"] == "Filled in XO TOUR Llif3"

    undone = run(state.actions.undo(action["id"], action["thread_id"]))
    assert undone["ok"]
    song = music.library(state).songs[song_id]
    assert song["title"].startswith("lil uzi vert - xo tour") and song["artist"] is None and song["cover"] is None
    # Undone stays undone: the sweep does not fill it again.
    assert song_id not in music_fill.missed(state)


def test_tags_and_typed_values_stay_but_a_quick_artist_is_completed(state, catalogue):
    catalogue.answers = {"xo tour llif3": [XO]}
    lib, rap = add(state, "Rap", "song.wav", title="XO Tour Llif3")
    [song_id] = rap["songs"]
    run(music_edit.edit_song(state, song_id, {"artist": "lil uzi", "album": "Mine"}))
    run(music_fill.fill(state, [song_id], force=True))
    song = lib.songs[song_id]
    assert song["artist"] == "Lil Uzi Vert"  # completed
    assert song["album"] == "Mine"  # typed, kept
    assert song["title"] == "XO Tour Llif3"  # a tag, kept
    assert song["year"] == 2017  # empty, filled


def test_another_artist_is_never_taken(state, catalogue):
    other = Candidate("itunes", "Closer", "The Chainsmokers", "Collage", 2016, "Pop", "https://img.example/c.jpg")
    catalogue.answers = {"closer": [other]}
    lib, rock = add(state, "Rock", "closer.wav", title="Closer", artist="Nine Inch Nails")
    [song_id] = rock["songs"]
    run(music_fill.fill(state, [song_id], ai=False))
    song = lib.songs[song_id]
    assert song["artist"] == "Nine Inch Nails" and song["album"] is None
    assert music_fill.book(state).state_of(song_id) == music_fill.TRIED


def test_complete_songs_are_not_looked_up(state, catalogue):
    lib, album = add(state, "Album", "a.wav", title="A", artist="X", album="Y", art=PNG)
    [song_id] = album["songs"]
    run(music_fill.fill(state, [song_id]))
    assert catalogue.calls == []
    assert music_fill.book(state).state_of(song_id) == music_fill.DONE


def test_the_album_the_folder_names_wins():
    single = Candidate("deezer", "XO Tour Llif3", "Lil Uzi Vert", "XO Tour Llif3", None, None, "s.jpg")
    assert music_fill._best([XO_DELUXE, XO, single], None).album == "Luv Is Rage 2"
    assert music_fill._best([XO_DELUXE, XO, single], "XO Tour Llif3").album == "XO Tour Llif3"


# -- close calls and the model ----------------------------------------------------------------


def test_a_close_call_waits_in_the_tray(acting_state, catalogue):
    state = acting_state
    catalogue.answers = {"xo tour llif3": [XO, XO_DELUXE]}
    lib, internet = add(state, "Internet", "xo tour llif3.wav")
    [song_id] = internet["songs"]
    run(music_fill.fill(state, [song_id], ai=False))
    song = lib.songs[song_id]
    assert song["artist"] is None  # not sure: nothing applied
    [tray] = music_fill.suggestions(state)
    assert {c["field"]: c["to"] for c in tray["changes"]}["artist"] == "Lil Uzi Vert"
    assert tray["covers"] == ["https://img.example/lir2.jpg", "https://img.example/deluxe.jpg"]
    assert music_fill.suggestion_count(state) == 1

    client = make_client(state, music_api.router)
    res = client.post("/api/music/suggestions/accept", json={"songs": [song_id], "covers": {song_id: "https://img.example/deluxe.jpg"}}).json()
    assert res["changed"] == [song_id] and res["action"]
    song = music.library(state).songs[song_id]
    assert song["artist"] == "Lil Uzi Vert" and song["cover"].startswith("attachments/")
    assert music_fill.suggestion_count(state) == 0
    # The owner's own approval: not marked as applied without review.
    assert not state.actions.list(limit=1)[0].get("auto_applied")


def test_dismissed_is_left_alone(state, catalogue):
    catalogue.answers = {"xo tour llif3": [XO]}
    lib, internet = add(state, "Internet", "xo tour llif3.wav")
    [song_id] = internet["songs"]
    run(music_fill.fill(state, [song_id], ai=False))
    assert make_client(state, music_api.router).post("/api/music/suggestions/dismiss", json={}).json() == {"dismissed": 1}
    assert music_fill.book(state).state_of(song_id) == music_fill.TRIED
    assert song_id not in music_fill.missed(state)


def test_the_model_reads_the_folder(acting_state, catalogue, monkeypatch):
    state = acting_state
    catalogue.answers = {"xo tour llif3": [XO]}
    lib, uzi = add(state, "Lil Uzi Vert", "xo tour llif3.wav", "untitled 7.wav")
    xo, untitled = sorted(uzi["songs"], key=lambda s: lib.songs[s]["title"], reverse=True)
    provider = model(monkeypatch, {"songs": [
        {"id": xo, "candidate": 1, "confidence": "sure", "reason": "The folder is the artist."},
        {"id": untitled, "confidence": "unknown"},
    ]})
    report = run(music_fill.fill(state, [xo, untitled]))
    assert report["filled"] == 1 and report["tried"] == 1
    assert lib.songs[xo]["artist"] == "Lil Uzi Vert"
    assert music_fill.book(state).state_of(untitled) == music_fill.TRIED
    sent = json.loads(provider.seen[0][0]["content"])
    assert sent["folder"] == "Lil Uzi Vert"
    assert {s["id"] for s in sent["songs"]} == {xo, untitled}
    assert sent["songs"][0]["candidates"][0]["artist"] in ("Lil Uzi Vert", None)


def test_a_likely_reading_is_a_close_call(state, catalogue, monkeypatch):
    lib, misc = add(state, "Misc", "track 4.wav")
    [song_id] = misc["songs"]
    model(monkeypatch, {"songs": [{"id": song_id, "artist": "Someone", "title": "Track Four", "confidence": "likely", "reason": "A guess."}]})
    run(music_fill.fill(state, [song_id]))
    [tray] = music_fill.suggestions(state)
    assert tray["reason"] == "A guess." and lib.songs[song_id]["artist"] is None


def test_a_big_import_waits_for_the_owner(state, catalogue, monkeypatch):
    lib, big = add(state, "Big", *[f"t{i}.wav" for i in range(music_fill.AI_LIMIT + 1)])
    provider = model(monkeypatch)
    report = run(music_fill.fill(state, big["songs"]))
    assert report["waiting"] == music_fill.AI_LIMIT + 1
    assert provider.seen == []  # the model was not asked
    assert music_fill.missed(state) == []  # and the sweep leaves them too


def test_without_a_model_the_sweep_tries_again(state, catalogue):
    lib, misc = add(state, "Misc", "mystery.wav")
    [song_id] = misc["songs"]
    run(music_fill.fill(state, [song_id]))  # no key in tests
    assert music_fill.book(state).songs[song_id] == {**music_fill.book(state).songs[song_id], "state": "waiting", "why": "no_ai"}
    assert music_fill.missed(state) == [song_id]


def test_the_sweep_runs_once_a_night(state, catalogue):
    state.settings.timezone = "UTC"
    state.timezone = "UTC"
    lib, misc = add(state, "Misc", "a.wav")
    utc = ZoneInfo("UTC")
    assert run(music_fill.sweep(state, now=datetime(2026, 11, 29, 3, 0, tzinfo=utc)))["reason"] == "early"
    first = run(music_fill.sweep(state, now=datetime(2026, 11, 29, 5, 0, tzinfo=utc)))
    assert first["ran"] and first["songs"] == 1
    assert run(music_fill.sweep(state, now=datetime(2026, 11, 29, 6, 0, tzinfo=utc)))["reason"] == "done"


def test_web_covers_for_a_song_named_but_bare(state, catalogue, monkeypatch):
    bare = Candidate("musicbrainz", "XO TOUR Llif3", "Lil Uzi Vert", "Luv Is Rage 2", 2017, None, None)
    catalogue.answers = {"xo tour llif3": [bare]}

    async def brave(state, query):
        return ["https://web.example/1.jpg", "https://web.example/2.jpg"]

    monkeypatch.setattr(music_fill, "_brave_covers", brave)
    lib, rap = add(state, "Rap", "x.wav", title="XO TOUR Llif3", artist="Lil Uzi Vert")
    [song_id] = rap["songs"]
    run(music_fill.fill(state, [song_id]))
    assert lib.songs[song_id]["album"] == "Luv Is Rage 2"
    [tray] = music_fill.suggestions(state)
    assert tray["changes"] == [] and tray["covers"] == ["https://web.example/1.jpg", "https://web.example/2.jpg"]


# -- when it runs ----------------------------------------------------------------------------------


def test_an_import_queues_the_pass(state, catalogue, monkeypatch):
    monkeypatch.setattr(music_fill, "AUTO", True)
    monkeypatch.setattr(music_fill, "SETTLE_SECONDS", 0)
    catalogue.answers = {"xo tour llif3": [XO]}
    root = inbox(state)
    make_wav(root / "Rap" / "lil uzi vert - xo tour llif3.wav", seed=5)

    async def scenario():
        from app import music_inbox

        await music_inbox.scan(state)
        await music_inbox.scan(state)
        await music_fill.settle(state)

    run(scenario())
    lib = music.library(state)
    [song_id] = folder_named(lib, "Rap")["songs"]
    assert lib.songs[song_id]["artist"] == "Lil Uzi Vert"


def test_typing_an_artist_queues_a_lookup_only_pass(state, catalogue, monkeypatch):
    lib, rap = add(state, "Rap", "song.wav", title="XO Tour Llif3")
    [song_id] = rap["songs"]
    monkeypatch.setattr(music_fill, "AUTO", True)
    client = make_client(state, music_api.router)
    assert client.patch(f"/api/music/songs/{song_id}", json={"fields": {"artist": "lil uzi"}}).status_code == 200
    assert music_fill._queue(state).items == {song_id: (False, True)}


def test_the_tool_runs_it_with_the_model(acting_state, catalogue, monkeypatch):
    from test_music_tools import tool

    lib, misc = add(acting_state, "Misc", "a.wav", "b.wav")
    music_fill.book(acting_state).mark(misc["songs"][0], music_fill.DONE)
    out = tool(acting_state, "music_fill", {"action": "status"})
    assert out["counts"]["done"] == 1 and "No close calls" in out["note"]
    calls = []

    async def fill(state, ids, *, ai=None, force=False, job="music_fill"):
        calls.append((ids, ai, force))

    monkeypatch.setattr(music_fill, "fill", fill)
    monkeypatch.setattr(music_fill, "AUTO", True)

    async def ask():
        out = await execute_tool(acting_state, "t", "music_fill", {"action": "run", "folder": "Misc"})
        await music_fill.settle(acting_state)
        return json.loads(out)

    out = run(ask())
    # The one already filled is skipped; the other goes, with the model.
    assert out["queued"] == 1 and calls == [([misc["songs"][1]], True, True)]


# -- settings and the tray count -------------------------------------------------------------------


def test_settings_rows_start_on_haiku_at_low(state):
    from test_autocorrect import ai_settings

    for name, value in vars(ai_settings()).items():
        setattr(state.settings, name, value)
    client = make_client(state, meta_api.router)
    got = client.get("/api/settings/omnia").json()
    assert got["music_fill_model"] == got["music_sweep_model"] == "claude-haiku-5-5"
    assert (got["music_fill_reasoning"], got["music_fill_reasoning_in_effect"]) == ("inherit", "low")
    got = client.put("/api/settings/omnia", json={"music_sweep_model": "claude-sonnet-5-5", "music_fill_reasoning": "medium"}).json()
    assert got["music_sweep_model"] == "claude-sonnet-5-5" and got["music_fill_model"] == "claude-haiku-5-5"
    assert got["music_fill_reasoning_in_effect"] == "medium"
    got = client.put("/api/settings/omnia", json={"music_sweep_model": "claude-haiku-5-5"}).json()
    assert got["music_sweep_model"] == "claude-haiku-5-5"
    ai = json.loads((state.settings.data_dir / "ai.json").read_text())
    assert "anthropic" not in ai.get("music_sweep_models", {})


def test_the_tray_count_includes_music(state, catalogue):
    from app.api import overseer as overseer_api

    catalogue.answers = {"xo tour llif3": [XO]}
    lib, internet = add(state, "Internet", "xo tour llif3.wav")
    run(music_fill.fill(state, internet["songs"], ai=False))
    counts = make_client(state, overseer_api.router).get("/api/pending/count").json()
    assert counts["music"] == 1


def test_undo_keeps_a_cover_another_song_now_wears(acting_state, catalogue):
    state = acting_state
    catalogue.answers = {"xo tour llif3": [XO]}
    lib, internet = add(state, "Internet", "lil uzi vert - xo tour llif3.wav")
    lib, uzi = add(state, "Lil Uzi Vert", "xo tour llif3.wav")
    [first] = internet["songs"]
    [second] = uzi["songs"]
    run(music_fill.fill(state, [first]))
    cover = lib.songs[first]["cover"]
    run(music_fill.fill(state, [second], ai=False))
    run(music_fill.accept(state, [second]))
    assert lib.songs[second]["cover"] == cover  # the same picture
    action = next(a for a in state.actions.list(limit=5) if a["summary"].startswith("Filled in"))
    assert run(state.actions.undo(action["id"], action["thread_id"]))["ok"]
    lib = music.library(state)
    assert lib.songs[first]["cover"] is None
    assert lib.songs[second]["cover"] == cover
    assert state.store.resolve_attachment(cover).is_file()


def test_with_no_model_the_offer_is_the_artist_the_folder_names(state, catalogue):
    driveways = Candidate("itunes", "XO Tour Llif3", "Driveways", "Covers", 2019, None, "https://img.example/d.jpg")
    catalogue.answers = {"xo tour llif3": [driveways, XO, XO_DELUXE]}
    lib, uzi = add(state, "Lil Uzi Vert", "xo tour llif3.wav")
    run(music_fill.fill(state, uzi["songs"], ai=False))
    [tray] = music_fill.suggestions(state)
    assert {c["field"]: c["to"] for c in tray["changes"]}["artist"] == "Lil Uzi Vert"
    # Elsewhere, the artist most catalogues agree on.
    assert music_fill._likeliest([driveways, XO, XO_DELUXE], "Internet").artist == "Lil Uzi Vert"
