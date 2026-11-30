"""Music: looking songs and covers up on free public catalogues.

iTunes Search, Deezer and MusicBrainz (with the Cover Art Archive) need no
key. They answer "what is this song" (artist, title, album, year, genre) and
"what does its cover look like". OMNIA's cover search uses them now; the
fill-in pass (Deploy 5b, MUSIC.md section 7) builds on the same calls.

Everything that comes back is outside text: tool results built from it are
classed as lookup results (overseer/tools.py), never as the app's own words.
A provider that fails or times out is skipped; the others still answer.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
from dataclasses import asdict, dataclass

import httpx

from .media_lookup import USER_AGENT

log = logging.getLogger(__name__)

TIMEOUT = 8.0
ITUNES = "https://itunes.apple.com/search"
DEEZER = "https://api.deezer.com/search"
MUSICBRAINZ = "https://musicbrainz.org/ws/2/recording/"
COVER_ART = "https://coverartarchive.org/release/{id}/front-500"
# The gap each catalogue wants between requests: MusicBrainz answers 503 to
# more than about one a second, iTunes Search allows about twenty a minute.
# The fill-in pass asks song after song, so it keeps to them.
GAPS = {"musicbrainz": 1.1, "itunes": 3.1}
_next: dict[str, float] = {}


async def _turn(name: str) -> None:
    """Wait for this catalogue's next free slot. No await between reading and
    taking the slot, so callers on one loop never share one."""
    gap = GAPS.get(name, 0.0)
    if not gap:
        return
    now = time.monotonic()
    start = max(now, _next.get(name, 0.0))
    _next[name] = start + gap
    if start > now:
        await asyncio.sleep(start - now)


@dataclass
class Candidate:
    source: str
    title: str | None
    artist: str | None
    album: str | None
    year: int | None
    genre: str | None
    cover: str | None

    def as_dict(self) -> dict:
        return asdict(self)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}, follow_redirects=True
    )


def _year(value) -> int | None:
    match = re.match(r"\s*(\d{4})", str(value or ""))
    return int(match.group(1)) if match else None


def _json(response: httpx.Response) -> dict:
    """The body of a good answer; a refusal (MusicBrainz's 503 when asked too
    often) raises, and search() logs and skips that provider."""
    response.raise_for_status()
    return response.json()


async def _itunes(client: httpx.AsyncClient, term: str, album: bool) -> list[Candidate]:
    params = {"term": term, "media": "music", "entity": "album" if album else "song", "limit": 6}
    await _turn("itunes")
    data = _json(await client.get(ITUNES, params=params))
    out = []
    for r in data.get("results", []):
        art = r.get("artworkUrl100") or ""
        out.append(Candidate(
            source="itunes",
            title=None if album else r.get("trackName"),
            artist=r.get("artistName"),
            album=r.get("collectionName"),
            year=_year(r.get("releaseDate")),
            genre=r.get("primaryGenreName"),
            # The same image is served at any size the path asks for.
            cover=art.replace("100x100bb", "1200x1200bb") if art else None,
        ))
    return out


async def _deezer(client: httpx.AsyncClient, artist: str, title: str, album: bool) -> list[Candidate]:
    if album:
        url, query = DEEZER + "/album", f'artist:"{artist}" album:"{title}"' if artist else title
    else:
        url, query = DEEZER, f'artist:"{artist}" track:"{title}"' if artist else title
    data = _json(await client.get(url, params={"q": query, "limit": 6}))
    out = []
    for r in data.get("data", []) or []:
        alb = r if album else (r.get("album") or {})
        out.append(Candidate(
            source="deezer",
            title=None if album else r.get("title"),
            artist=(r.get("artist") or {}).get("name"),
            album=alb.get("title"),
            year=None,
            genre=None,
            cover=alb.get("cover_xl") or alb.get("cover_big"),
        ))
    return out


async def _musicbrainz(client: httpx.AsyncClient, artist: str, title: str) -> list[Candidate]:
    await _turn("musicbrainz")
    query = f'recording:"{title}"' + (f' AND artist:"{artist}"' if artist else "")
    data = _json(await client.get(MUSICBRAINZ, params={"query": query, "fmt": "json", "limit": 4}))
    out = []
    for r in data.get("recordings", []) or []:
        releases = r.get("releases") or []
        release = releases[0] if releases else {}
        credit = r.get("artist-credit") or []
        out.append(Candidate(
            source="musicbrainz",
            title=r.get("title"),
            artist=credit[0].get("name") if credit else None,
            album=release.get("title"),
            year=_year(release.get("date") or r.get("first-release-date")),
            genre=None,
            cover=COVER_ART.format(id=release["id"]) if release.get("id") else None,
        ))
    return out


async def search(artist: str | None, title: str | None, album: str | None = None, *, albums: bool = False) -> list[Candidate]:
    """Candidates for a song (or, with ``albums``, an album) from every
    catalogue at once, best-known sources first."""
    artist = (artist or "").strip()
    title = (title or "").strip()
    album = (album or "").strip()
    name = album if albums else title
    if not name and not artist:
        return []
    term = " ".join(x for x in (artist, name) if x)
    async with _client() as client:
        jobs = [_itunes(client, term, albums), _deezer(client, artist, name, albums)]
        if not albums and title:
            jobs.append(_musicbrainz(client, artist, title))
        results = await asyncio.gather(*jobs, return_exceptions=True)
    out: list[Candidate] = []
    for result in results:
        if isinstance(result, BaseException):
            log.info("music lookup failed: %s", result)
            continue
        out.extend(result)
    return out


# -- matching -----------------------------------------------------------------------

_JUNK = re.compile(
    r"[\(\[](?:[^\)\]]*?(?:official|audio|video|lyrics?|visuali[sz]er|hq|hd|\d{3}\s*kbps|explicit|clean|remaster(?:ed)?)[^\)\]]*)[\)\]]",
    re.IGNORECASE,
)


def fold(text: str | None) -> str:
    """For comparing names: no accents, case, punctuation or "feat." tails."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = re.split(r"\s+(?:feat\.?|ft\.?|featuring)\s+", text)[0]
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def clean_title(raw: str) -> tuple[str | None, str]:
    """A filename-ish title split into (artist, title) with the junk taken
    off: "lil uzi vert - xo tour llif3 (official audio) [320kbps]" ->
    ("lil uzi vert", "xo tour llif3")."""
    text = _JUNK.sub("", raw)
    text = re.sub(r"\s+", " ", text.replace("_", " ")).strip(" -")
    match = re.match(r"^\s*(?:\d{1,3}[\s.\-]+)?(.+?)\s+[-–—]\s+(.+)$", text)
    if match and not match.group(1).strip().isdigit():
        return match.group(1).strip(), match.group(2).strip()
    if match:  # "03 - Closer": a track number, not an artist
        return None, match.group(2).strip()
    return None, re.sub(r"^\d{1,3}[\s.\-]+", "", text).strip()


def same_artist(known: str | None, found: str | None) -> bool:
    """The same artist, allowing a quick entry: "lil uzi" for "Lil Uzi Vert"."""
    a, b = fold(known), fold(found)
    if not a or not b:
        return False
    return a == b or b.startswith(a + " ") or a.startswith(b + " ")


def sure_match(artist: str | None, title: str | None, candidate: Candidate) -> bool:
    """A candidate that is certainly this song: the same title and artist."""
    return bool(title) and fold(title) == fold(candidate.title) and same_artist(artist, candidate.artist)
