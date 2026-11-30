"""Music: exports, the only way songs leave the server in bulk.

There is no button for this (MUSIC.md 7): the owner asks OMNIA, which links
one song's original file, or zips several here. A zip lives in
`data/music/exports/` for a day and is served at /api/music/exports/<id>.
Audio is already compressed, so the zip only stores.
"""
from __future__ import annotations

import asyncio
import re
import time
import uuid
import zipfile
from pathlib import Path

from .music import MusicLibrary

TTL = 24 * 60 * 60
EXPORT_ID = re.compile(r"[0-9a-f]{32}")


def _dir(lib: MusicLibrary) -> Path:
    return lib.audio_dir.parent / "exports"


def clear_old(lib: MusicLibrary, now: float | None = None) -> None:
    now = time.time() if now is None else now
    folder = _dir(lib)
    if not folder.is_dir():
        return
    for old in folder.glob("*.zip"):
        try:
            if now - old.stat().st_mtime > TTL:
                old.unlink(missing_ok=True)
        except OSError:
            continue


def path_for(lib: MusicLibrary, export_id: str) -> Path | None:
    if not EXPORT_ID.fullmatch(export_id):
        return None
    path = _dir(lib) / f"{export_id}.zip"
    return path if path.is_file() and time.time() - path.stat().st_mtime <= TTL else None


def _write(target: Path, files: list[tuple[Path, str]]) -> int:
    used: set[str] = set()
    tmp = target.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for path, name in files:
            if not path.is_file():
                continue
            stem, dot, ext = name.rpartition(".")
            unique, n = name, 2
            while unique.casefold() in used:
                unique = f"{stem} ({n}).{ext}" if dot else f"{name} ({n})"
                n += 1
            used.add(unique.casefold())
            zf.write(path, unique)
    tmp.replace(target)
    return len(used)


async def make_zip(lib: MusicLibrary, song_ids: list[str]) -> tuple[str, int]:
    """Zip the songs' original files. Returns (export id, files written)."""
    clear_old(lib)
    files = [(lib.audio_path(lib.songs[s]), lib.songs[s]["file"]) for s in song_ids if s in lib.songs]
    folder = _dir(lib)
    folder.mkdir(parents=True, exist_ok=True)
    export_id = uuid.uuid4().hex
    count = await asyncio.to_thread(_write, folder / f"{export_id}.zip", files)
    return export_id, count
