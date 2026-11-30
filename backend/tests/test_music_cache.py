"""Music, Deploy 6: counting, scoring, the night shift, the manifest and what
devices report (backend/app/music_cache.py). The scoring and the plan the
devices make (frontend lib/music/cache/plan.ts) share fixtures."""
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from app import music, music_cache, music_edit
from app.alerts import AlertQueue
from app.api import music as music_api
from app.music_history import history

from conftest import make_client
from test_music import folder_named, inbox, make_wav, scan_twice
from test_music_tools import tool

FIXTURES = Path(__file__).resolve().parents[2] / "frontend/src/lib/music/cache/fixtures"
UTC = timezone.utc


def run(coro):
    return asyncio.run(coro)


def seed(state):
    root = inbox(state)
    for i, name in enumerate("abc", 1):
        make_wav(root / "Rap" / f"{name}.wav", seed=i, title=name.upper())
    scan_twice(state)
    lib = music.library(state)
    return lib, folder_named(lib, "Rap")["songs"]


def play(state, song, when, seconds=40.0, repeat=False, device="phone"):
    history(state).record(song, device, seconds, 60, "finished", repeat, None, started_at=when)


# -- the shared fixtures ------------------------------------------------------------------


def test_scoring_matches_the_shared_fixtures():
    data = json.loads((FIXTURES / "score.json").read_text())
    assert data["params"] == music_cache.PARAMS
    for case in data["cases"]:
        got = music_cache.score_songs(case["rows"], set(case["liked"]), case["today"])
        assert got == case["expect"], case["name"]


def test_the_manifest_has_the_shape_the_plan_fixtures_use(state):
    lib, (a, b, c) = seed(state)
    real = music_cache.manifest(state)
    cases = json.loads((FIXTURES / "plan.json").read_text())["cases"]
    fixture_song = cases[0]["manifest"]["songs"][0]
    assert set(real["songs"][0]) == set(fixture_song)
    assert set(real) >= set(cases[0]["manifest"])


# -- counting -------------------------------------------------------------------------------


def test_plays_count_on_the_owners_day(state):
    state.timezone = "America/New_York"
    lib, (a, b, c) = seed(state)
    # 02:00 UTC on the 28th is still the 27th in New York.
    play(state, a, datetime(2026, 11, 28, 2, 0, tzinfo=UTC))
    play(state, a, datetime(2026, 11, 28, 15, 0, tzinfo=UTC))
    play(state, a, datetime(2026, 11, 28, 15, 5, tzinfo=UTC), seconds=12)  # a skip
    got = music_cache.stats(state, now=datetime(2026, 11, 28, 18, 0, tzinfo=UTC))
    assert got[a]["listens"] == 2 and got[a]["today"] == 1
    assert b not in got


def test_liked_songs_score_more(state):
    lib, (a, b, c) = seed(state)
    when = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
    for song in (a, b):
        play(state, song, when)
    run(music_edit.set_liked(state, a, True))
    got = music_cache.stats(state, now=when)
    assert got[a]["score"] == 1.25 and got[b]["score"] == 1.0


# -- the night shift ---------------------------------------------------------------------------


def test_the_night_shift_runs_once_a_night_after_three(state):
    state.timezone = "UTC"
    lib, (a, b, c) = seed(state)
    for _ in range(6):
        play(state, a, datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    # Never ranked: at once, whatever the hour.
    assert music_cache.night_shift(state, now=datetime(2026, 11, 28, 1, 0, tzinfo=UTC))
    first = music_cache.night(state)
    assert first["day"] == "2026-11-28" and first["eligible"] == [a]
    assert not music_cache.night_shift(state, now=datetime(2026, 11, 28, 5, 0, tzinfo=UTC))
    assert not music_cache.night_shift(state, now=datetime(2026, 11, 29, 2, 59, tzinfo=UTC))
    assert music_cache.night_shift(state, now=datetime(2026, 11, 29, 3, 0, tzinfo=UTC))
    assert music_cache.night(state)["day"] == "2026-11-29"


def test_the_manifest_carries_the_nights_ranking_and_todays(state):
    state.timezone = "UTC"
    lib, (a, b, c) = seed(state)
    night = datetime(2026, 11, 28, 3, 0, tzinfo=UTC)
    for _ in range(6):
        play(state, a, datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    music_cache.night_shift(state, now=night)
    # Played six times today, after the night shift: promoted, not yet ranked.
    for _ in range(6):
        play(state, b, datetime(2026, 11, 28, 10, 0, tzinfo=UTC))
    got = {s["id"]: s for s in music_cache.manifest(state, now=datetime(2026, 11, 28, 12, 0, tzinfo=UTC))["songs"]}
    assert got[a]["night_eligible"] and got[a]["night"] > 0
    assert got[b]["promoted"] and got[b]["eligible"] and not got[b]["night_eligible"] and got[b]["night"] is None
    assert not got[c]["eligible"] and got[c]["score"] == 0


def test_a_new_copy_changes_the_version_and_a_details_edit_does_not(state):
    lib, (a, b, c) = seed(state)
    before = {s["id"]: s for s in music_cache.manifest(state)["songs"]}
    run(music_edit.edit_song(state, a, {"title": "Renamed"}))
    assert {s["id"]: s for s in music_cache.manifest(state)["songs"]}[a]["version"] == before[a]["version"]
    song = lib.songs[a]
    folder = lib.audio_path(song).parent
    (folder / "stream.mp3").write_bytes(b"ID3" + b"\0" * 100)
    song["stream"] = {"file": "stream.mp3"}
    after = {s["id"]: s for s in music_cache.manifest(state)["songs"]}[a]
    assert after["version"] == "stream.mp3:103" and after["bytes"] == 103
    # Lossless asks for the original (there is no lossless copy of a WAV here).
    assert {s["id"]: s for s in music_cache.manifest(state, lossless=True)["songs"]}[a]["version"] == before[a]["version"]


def test_deleted_songs_leave_the_manifest(state):
    lib, (a, b, c) = seed(state)
    run(music_edit.trash_songs(state, [a]))
    assert a not in {s["id"] for s in music_cache.manifest(state)["songs"]}


# -- devices -----------------------------------------------------------------------------------


def test_a_device_reports_and_a_sync_that_ran_out_of_time_is_told(state):
    state.alerts = AlertQueue(Path(state.settings.data_dir))
    lib, (a, b, c) = seed(state)
    for _ in range(7):
        play(state, a, datetime.now(UTC))
    client = make_client(state, music_api.router)
    res = client.post("/api/music/cache/report", json={
        "device": "phone1", "name": "iPhone", "cap": 5 * 1024**3, "used": 20 * 1024**2,
        "songs": [{"id": a, "area": "earned"}, {"id": b, "area": "streamed"}],
        "left": 12, "left_bytes": 96 * 1024**2, "timed_out": True,
    })
    assert res.json() == {"ok": True}
    [alert] = state.alerts._read()
    assert alert["title"] == "Music sync on iPhone stopped" and "12 songs (96 MB)" in alert["body"]
    # Told once a day per device.
    client.post("/api/music/cache/report", json={"device": "phone1", "name": "iPhone", "left": 3, "timed_out": True})
    assert len(state.alerts._read()) == 1

    client.post("/api/music/cache/report", json={
        "device": "phone1", "name": "iPhone", "used": 20 * 1024**2,
        "songs": [{"id": a, "area": "earned"}, {"id": b, "area": "streamed"}],
    })
    [device] = tool(state, "music_library", {"view": "offline"})["devices"]
    assert device["device"] == "iPhone" and device["used_mb"] == 20 and device["waiting"] == 0
    whys = {s["title"]: s["why"] for s in device["songs"]}
    assert whys["A"].startswith("played 7 times today") and whys["B"].startswith("played on this device lately")


def test_no_device_yet_says_so(state):
    seed(state)
    out = tool(state, "music_library", {"view": "offline"})
    assert out["devices"] == [] and "No device" in out["note"]


def test_the_manifest_route(state):
    lib, (a, b, c) = seed(state)
    got = make_client(state, music_api.router).get("/api/music/cache/manifest?lossless=1").json()
    assert {s["id"] for s in got["songs"]} == {a, b, c}
    assert got["client"]["cap_bytes"] == 5 * 1024**3 and got["client"]["sync_minutes"] == 10


def test_the_stream_names_its_version_as_the_manifest_does(state):
    lib, (a, b, c) = seed(state)
    res = make_client(state, music_api.router).get(f"/api/music/stream/{a}")
    listed = {s["id"]: s for s in music_cache.manifest(state)["songs"]}[a]
    assert res.status_code == 200 and res.headers["x-music-version"] == listed["version"]
    assert int(res.headers["content-length"]) == listed["bytes"]
