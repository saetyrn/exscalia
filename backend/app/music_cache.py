"""Music: what each device keeps offline (MUSIC.md 6).

Every device keeps up to its cap (5 GB unless set) of songs, so what is played
most plays without going through the tunnel: the last 100 songs it played
(the streamed area) and the rest earned by listening (the earned area). The
server counts, scores and ranks; each device works out its own plan from the
manifest (frontend lib/music/cache/plan.ts) and reports back what it holds.

Counting: a listen is 30 seconds of one play (music_history records the
seconds); a repeat is a listen started by repeat-one or a replay. Points: 1
per listen, 1.5 per repeat, at most 3 per song per local day, halved every
60 days; a liked song's score x1.25. Every device's plays count. A song earns
a place after more than 5 listens or more than 3 repeats; one played more
than 5 times today is promoted at once.

The earned ranking is frozen at the night shift (03:00 local): a device
re-ranks only when a new night arrives, so the same songs stay through the
day. score_songs is pure (no clock, no zone) and, with plan.ts, pinned by the
shared fixtures in frontend/src/lib/music/cache/fixtures.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timezone
from pathlib import Path

from . import music, music_convert
from .music_history import history
from .tz import user_tz
from .vault.internal import atomic_json, iso_utc, read_json, utc_now

log = logging.getLogger(__name__)

PARAMS: dict[str, float] = {
    "listen_seconds": 30,
    "listen_points": 1,
    "repeat_points": 1.5,
    "day_cap": 3,
    "half_life_days": 60,
    "liked_boost": 1.25,
    "earn_listens": 5,  # more than this many listens earns a place
    "earn_repeats": 3,  # or more than this many repeats
    "promote_today": 5,  # more than this many listens today: promoted at once
}
# What every device is told about the shape of its cache.
CLIENT = {
    "cap_bytes": 5 * 1024**3,
    "streamed_songs": 100,
    "keep_ratio": 1.5,  # a held song gives way only to one scoring this much more
    "sync_minutes": 10,
}
NIGHT_HOUR = 3
TICK_SECONDS = 15 * 60
MAX_DEVICES = 20


# -- scoring (pure) -------------------------------------------------------------------


def score_songs(rows: list[dict], liked: set[str], today: str, params: dict = PARAMS) -> dict[str, dict]:
    """Each song's counts and score from its plays. `rows` are plays as
    {"song", "day" (a local ISO date), "seconds", "repeat"}; `today` the local
    date the score is for. Reads no clock and no zone."""
    when = date.fromisoformat(today)
    out: dict[str, dict] = {}
    points: dict[str, dict[str, float]] = {}
    for row in rows:
        if float(row.get("seconds") or 0) < params["listen_seconds"]:
            continue  # a skip costs nothing and earns nothing
        song, day, repeat = row["song"], row["day"], bool(row.get("repeat"))
        stat = out.setdefault(song, {"listens": 0, "repeats": 0, "today": 0})
        stat["listens"] += 1
        stat["repeats"] += int(repeat)
        stat["today"] += int(day == today)
        days = points.setdefault(song, {})
        days[day] = days.get(day, 0.0) + (params["repeat_points"] if repeat else params["listen_points"])
    for song, stat in out.items():
        score = 0.0
        for day, earned in points[song].items():
            age = max(0, (when - date.fromisoformat(day)).days)
            score += min(params["day_cap"], earned) * 0.5 ** (age / params["half_life_days"])
        if song in liked:
            score *= params["liked_boost"]
        stat["score"] = round(score, 4)
        stat["promoted"] = stat["today"] > params["promote_today"]
        stat["eligible"] = (
            stat["listens"] > params["earn_listens"]
            or stat["repeats"] > params["earn_repeats"]
            or stat["promoted"]
        )
    return out


# -- what the plays say --------------------------------------------------------------


def _rows(state) -> list[dict]:
    """Every play, its day on the owner's clock."""
    tz = user_tz(state)
    out = []
    for play in history(state).plays():
        try:
            day = datetime.fromisoformat(play["started_at"]).astimezone(tz).date().isoformat()
        except (TypeError, ValueError):
            continue
        out.append({"song": play["song"], "day": day, "seconds": play["seconds"], "repeat": bool(play["repeat"])})
    return out


def _today(state, now: datetime | None = None) -> str:
    tz = user_tz(state)
    return (now or datetime.now(timezone.utc)).astimezone(tz).date().isoformat()


def stats(state, now: datetime | None = None) -> dict[str, dict]:
    lib = music.library(state)
    return score_songs(_rows(state), set(lib.liked), _today(state, now))


# -- the night shift --------------------------------------------------------------------


def _dir(state) -> Path:
    return Path(state.settings.data_dir) / "music" / "cache"


def night(state) -> dict:
    """The ranking the earned area follows today: {"day", "at", "scores",
    "eligible"}. Empty until the first night shift (or first boot) runs."""
    raw = read_json(_dir(state) / "night.json", {}, skip_corrupt=True)
    return raw if isinstance(raw, dict) else {}


def night_shift(state, *, now: datetime | None = None, force: bool = False) -> bool:
    """Re-rank once a local day after 03:00, and at once when there has never
    been a ranking. True when it ran."""
    tz = user_tz(state)
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    current = night(state)
    today = local.date().isoformat()
    if not force and current.get("day"):
        if current["day"] == today or local.hour < NIGHT_HOUR:
            return False
    scored = stats(state, now)
    snapshot = {
        "day": today,
        "at": iso_utc(utc_now()),
        "scores": {s: v["score"] for s, v in scored.items() if v["score"] > 0},
        "eligible": sorted(s for s, v in scored.items() if v["eligible"]),
    }
    _dir(state).mkdir(parents=True, exist_ok=True)
    atomic_json(_dir(state) / "night.json", snapshot, fsync=False)
    live = getattr(state, "live", None)
    if live is not None:
        # Open apps sync soon after rather than at their next half hour.
        live.publish({"type": "music", "path": f"{music.MUSIC_DIR}/cache"})
    log.info("music night shift: %d ranked, %d eligible", len(snapshot["scores"]), len(snapshot["eligible"]))
    return True


async def ticker(state) -> None:
    # On the loop, not a thread: it reads the library the loop writes. A
    # thousand songs and their plays take milliseconds.
    while True:
        try:
            night_shift(state)
        except Exception:
            log.warning("music night shift failed", exc_info=True)
        await asyncio.sleep(TICK_SECONDS)


# -- the manifest ------------------------------------------------------------------------


def manifest(state, *, lossless: bool = False, now: datetime | None = None) -> dict:
    """Every playable song with what a device needs to plan: the version and
    size of the file it would download (the MP3 copy, or with Lossless on the
    lossless one), today's score and counts, and the night's ranking."""
    lib = music.library(state)
    scored = stats(state, now)
    ranked = night(state)
    night_scores = ranked.get("scores") or {}
    night_eligible = set(ranked.get("eligible") or [])
    songs = []
    for song_id, song in lib.songs.items():
        if song.get("trashed") or song.get("missing"):
            continue
        path, _mime = music_convert.pick_file(lib, song, lossless)
        try:
            size = path.stat().st_size
        except OSError:
            continue
        stat = scored.get(song_id) or {}
        songs.append({
            "id": song_id,
            # The id is the original's digest; the file served for it changes
            # when a copy is made (or Lossless is switched), and so does this.
            "version": f"{path.name}:{size}",
            "bytes": size,
            "score": stat.get("score", 0.0),
            "night": night_scores.get(song_id),
            "eligible": bool(stat.get("eligible")),
            "night_eligible": song_id in night_eligible,
            "promoted": bool(stat.get("promoted")),
            "listens": stat.get("listens", 0),
            "repeats": stat.get("repeats", 0),
            "today": stat.get("today", 0),
        })
    return {"today": _today(state, now), "night": ranked.get("day"), "client": CLIENT, "songs": songs}


# -- what devices hold ----------------------------------------------------------------------


def devices(state) -> dict[str, dict]:
    raw = read_json(_dir(state) / "devices.json", {}, skip_corrupt=True)
    return raw if isinstance(raw, dict) else {}


async def report(state, body: dict) -> dict:
    """A device after a sync: what it holds now, and what it could not
    finish. A sync stopped by its ten minutes with songs left is told to the
    owner, once a day per device."""
    device = str(body.get("device") or "")[:40]
    if not device:
        return {"ok": False}
    known = devices(state)
    songs = [
        {"id": str(s.get("id"))[:40], "area": "earned" if s.get("area") == "earned" else "streamed"}
        for s in (body.get("songs") or [])[:5000]
        if isinstance(s, dict) and s.get("id")
    ]
    left = max(0, int(body.get("left") or 0))
    entry = {
        "name": str(body.get("name") or "Device")[:60],
        "cap": max(0, int(body.get("cap") or 0)),
        "used": max(0, int(body.get("used") or 0)),
        "songs": songs,
        "left": left,
        "left_bytes": max(0, int(body.get("left_bytes") or 0)),
        "at": iso_utc(utc_now()),
    }
    known[device] = entry
    if len(known) > MAX_DEVICES:  # devices long gone make way
        for old in sorted(known, key=lambda d: known[d].get("at") or "")[: len(known) - MAX_DEVICES]:
            known.pop(old, None)
    _dir(state).mkdir(parents=True, exist_ok=True)
    atomic_json(_dir(state) / "devices.json", known, fsync=False)
    if body.get("timed_out") and left:
        await _tell(state, device, entry)
    return {"ok": True}


async def _tell(state, device: str, entry: dict) -> None:
    from . import push_service

    queue = getattr(state, "alerts", None)
    if queue is None:
        return
    megabytes = round(entry["left_bytes"] / 1024**2)
    title = f"Music sync on {entry['name']} stopped"
    body = (
        f"{entry['left']} song{'s' if entry['left'] != 1 else ''} ({megabytes} MB) still to download "
        "after ten minutes. The rest comes the next time the app is open there."
    )
    key = f"music-sync:{device}:{_today(state)}"
    if queue.add([{"key": key, "title": title, "body": body, "source": "omnia"}]):
        await push_service.deliver(
            state, [{"title": title, "body": body, "url": "/settings", "source": "omnia", "tag": key}]
        )


def offline(state) -> list[dict]:
    """Every device that reported, with what it keeps and why, for OMNIA."""
    lib = music.library(state)
    scored = stats(state)
    ranked = night(state)
    out = []
    for entry in sorted(devices(state).values(), key=lambda e: e.get("at") or "", reverse=True):
        held = []
        for item in entry.get("songs") or []:
            song = lib.songs.get(item["id"])
            stat = scored.get(item["id"]) or {}
            if item["area"] == "streamed":
                why = "played on this device lately (the last 100 it played)"
            elif stat.get("promoted"):
                why = f"played {stat['today']} times today, so kept at once"
            else:
                why = (
                    f"earned: {stat.get('listens', 0)} listens, {stat.get('repeats', 0)} repeats, "
                    f"score {round((ranked.get('scores') or {}).get(item['id'], stat.get('score', 0)), 2)}"
                )
            held.append({
                "title": song.get("title") if song else None,
                "artist": song.get("artist") if song else None,
                "area": item["area"],
                "why": why if song else "deleted from the library; it goes at the next sync",
            })
        out.append({
            "device": entry.get("name"),
            "last_sync": entry.get("at"),
            "used_mb": round((entry.get("used") or 0) / 1024**2),
            "cap_mb": round((entry.get("cap") or 0) / 1024**2),
            "waiting": entry.get("left", 0),
            "songs": held,
        })
    return out

