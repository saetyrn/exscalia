"""Music lookups: cleaning titles, matching, and the catalogues' manners."""
import asyncio
import time

import httpx

from app import music_lookup as m


def test_clean_title():
    assert m.clean_title("lil uzi vert - xo tour llif3 (official audio) [320kbps]") == ("lil uzi vert", "xo tour llif3")
    assert m.clean_title("03 - Closer") == (None, "Closer")
    assert m.clean_title("07. Nine Inch Nails - Closer") == ("Nine Inch Nails", "Closer")
    assert m.clean_title("Closer_(Remastered)") == (None, "Closer")


def test_matching():
    assert m.same_artist("lil uzi", "Lil Uzi Vert")
    assert m.same_artist("Beyoncé", "Beyonce")
    assert not m.same_artist("Uzi", "Lil Uzi Vert")
    found = m.Candidate("itunes", "XO TOUR Llif3", "Lil Uzi Vert", "Luv Is Rage 2", 2017, "Rap", None)
    karaoke = m.Candidate("itunes", "XO TOUR Llif3 (Originally Performed by Lil Uzi Vert)", "Karaoke Freaks", None, None, None, None)
    assert m.sure_match("lil uzi", "xo tour llif3", found)
    assert not m.sure_match("lil uzi", "xo tour llif3", karaoke)
    assert not m.sure_match(None, "xo tour llif3", found)


def _transport(handler):
    def client():
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    return client


def test_a_refusing_catalogue_is_skipped(monkeypatch):
    def handler(request):
        if request.url.host == "musicbrainz.org":
            return httpx.Response(503, json={"error": "slow down"})
        if request.url.host == "itunes.apple.com":
            return httpx.Response(200, json={"results": [{
                "trackName": "Closer", "artistName": "Nine Inch Nails", "collectionName": "The Downward Spiral",
                "releaseDate": "1994-03-08T08:00:00Z", "primaryGenreName": "Rock",
                "artworkUrl100": "https://is1.example/a/100x100bb.jpg",
            }]})
        return httpx.Response(200, json={"data": []})

    monkeypatch.setattr(m, "_client", _transport(handler))
    monkeypatch.setattr(m, "GAPS", {})
    found = asyncio.run(m.search("Nine Inch Nails", "Closer"))
    assert [(c.source, c.album, c.year) for c in found] == [("itunes", "The Downward Spiral", 1994)]
    assert found[0].cover == "https://is1.example/a/1200x1200bb.jpg"


def test_musicbrainz_is_asked_at_most_about_once_a_second(monkeypatch):
    times = []

    def handler(request):
        times.append(time.monotonic())
        return httpx.Response(200, json={"recordings": []})

    monkeypatch.setattr(m, "GAPS", {"musicbrainz": 0.2})
    monkeypatch.setattr(m, "_next", {})

    async def three():
        async with _transport(handler)() as client:
            await asyncio.gather(*(m._musicbrainz(client, "A", "B") for _ in range(3)))

    asyncio.run(three())
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert len(times) == 3 and all(g >= 0.18 for g in gaps), gaps
