"""The pictures of the weather satellite, from EUMETSAT (https://view.eumetsat.int/): the clouds around a city, now and in the
last hours.

Meteosat makes a picture every ten minutes, and EUMETSAT publishes it half an hour later. The layer "GeoColour" is good by day and
by night: true colors, then infrared clouds above the lights of the cities. PSM asks which picture is the last one, every few
minutes at most; then for each picture once, for all the phones with the same page. The coasts and the borders are a picture of
their own, asked once: PSM draws them in a color that is seen on the clouds.

The maps that a phone may open are followed (ahead.py): all their pictures are asked ahead, the phone gets what is there, and does
not wait. The other ones are asked when a phone asks, with the picture before: the softkey that shows it answers at once.

A phone goes back by half hours. They are those of the clock, so that two phones, and the same phone later, ask for the same
pictures.

EUMETSAT receives the limits of a map, with its middle rounded to ten kilometers or so: nothing about a phone or a person. It
needs neither a key nor an account; its licence is CC BY 4.0. It asks for 20 maps per second at most, 8 together.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from PIL import Image

from voicepsm.models import Size
from voicepsm.weather import Place

log = logging.getLogger(__name__)

MAPS = "https://view.eumetsat.int/geoserver/ows"
LAYER = "https://view.eumetsat.int/geoserver/mtg_fd/rgb_geocolour/ows"  # what EUMETSAT says of this layer alone: a small answer
CLOUDS = "mtg_fd:rgb_geocolour"
LINES = "backgrounds:ne_10m_coastline,backgrounds:ne_boundary_lines_land"
CREDIT = "EUMETSAT / NASA"  # the lights of the cities are NASA's

EVERY = timedelta(minutes=10)  # Meteosat's pictures
STEP = timedelta(minutes=30)  # from one picture of a phone to the one before
AN_HOUR = timedelta(hours=1)
LAST_HOURS = timedelta(hours=6)  # how far back a phone goes, and how long the last picture is shown when no other one comes
PHONE_WAIT = 9.0  # what a phone waits for a picture
OLD_PHONE_WAIT = 4.0  # the same, when there is an older one to show
FRESH_SECONDS = 180  # younger than this, the time of the last picture is not asked again
RETRY_SECONDS = 60  # after a question without an answer
TIMEOUT = 8.0  # of a whole question
CONNECT_TIMEOUT = 5.0  # of its beginning
TOGETHER = 6  # questions at the same time
LARGEST_ANSWER = 8 * 1024 * 1024
MOST_KEPT = 200  # pictures kept in memory, 50 KB or so each, beside those of the maps that are followed
MOST_FOLLOWED = 60  # maps, with 20 pictures or so each
AHEAD_TOGETHER = 2  # questions at the same time for them: the phones have the others
GIVE_UP = 3  # questions without an answer, after which the others wait for the next time
LONGEST_RETRY_SECONDS = 600  # the wait of a question for them, after several ones without an answer
TROUBLE_SECONDS = 900  # what had no answer and is not asked again is forgotten
FINE = 2  # a map is asked this many times larger than the page, then reduced: sharper

SCALES = (10, 20, 50, 100, 200, 500, 1000, 2000)  # kilometers: the scale that is drawn on a picture has one of these lengths
EARTH = 6378137.0  # its radius in meters, as the maps of the web have it
SEEN = 72  # degrees around the point under the satellite, at 0 N 0 E: further, the ground is seen from the side


class SatelliteError(Exception):
    """EUMETSAT cannot say: the text is a sentence without its full stop."""


@dataclass(frozen=True)
class Map:
    """What a picture shows: so many kilometers around a place, on a page of this size."""

    latitude: float
    longitude: float
    around: int  # kilometers, on each side at least
    page: Size

    @classmethod
    def of(cls, place: Place, around: int, page: Size) -> Map:
        return cls(round(place.latitude, 1), round(place.longitude, 1), around, page)

    @property
    def _unit(self) -> float:
        """The meters of the map in a point of the page. A map of the web is larger than the ground, more so far from the equator."""
        return self.around * 1000 / math.cos(math.radians(self.latitude)) / (min(self.page) / 2)

    @property
    def box(self) -> str:
        """Its limits, for EUMETSAT: left, bottom, right, top."""
        x, y = _on_map(self.latitude, self.longitude)
        width, height = self._unit * self.page[0] / 2, self._unit * self.page[1] / 2
        return ",".join(str(round(v)) for v in (x - width, y - height, x + width, y + height))

    @property
    def scale(self) -> tuple[int, float]:
        """A round number of kilometers, and its length in points of the page: a fifth of its width at most. It is right around the
        city: on a map of the web, the same kilometers take more points toward the pole, and fewer toward the equator."""
        point = self.around / (min(self.page) / 2)  # kilometers
        length = max(length for length in SCALES if length <= point * self.page[0] / 5)
        return length, length / point

    def point(self, place: Place) -> tuple[float, float]:
        """Where a place is, in points of the page."""
        (x, y), (x0, y0) = _on_map(place.latitude, place.longitude), _on_map(self.latitude, self.longitude)
        return self.page[0] / 2 + (x - x0) / self._unit, self.page[1] / 2 - (y - y0) / self._unit


def _on_map(latitude: float, longitude: float) -> tuple[float, float]:
    """In the meters of a map of the web (EPSG:3857)."""
    return EARTH * math.radians(longitude), EARTH * math.log(math.tan(math.pi / 4 + math.radians(latitude) / 2))


def sees(place: Place) -> bool:
    """Is it on the side of the Earth that Meteosat looks at?"""
    return math.cos(math.radians(place.latitude)) * math.cos(math.radians(place.longitude)) > math.cos(math.radians(SEEN))


def before(at: datetime) -> datetime:
    """The half hour that a phone shows before this picture. It is twenty minutes older at least: else nothing moves."""
    return _half_hour(at - timedelta(minutes=20))


def _half_hour(at: datetime) -> datetime:
    return at - timedelta(minutes=at.minute % 30, seconds=at.second, microseconds=at.microsecond)


def shown(last: datetime) -> list[datetime]:
    """The pictures that a phone may show, the last one first."""
    times = [last]
    while times[-1] - STEP >= last - LAST_HOURS:
        times.append(before(times[-1]))
    return times


def _whole(file: bytes, kind: str, size: Size) -> bool:
    """Is it a picture of this kind and of this size, to its end? It is kept for hours: it is looked at first."""
    try:
        with Image.open(io.BytesIO(file), formats=(kind,)) as image:
            if image.size != size:
                return False
            image.load()
    except Exception:  # Pillow raises errors of many kinds
        return False
    return True


def _earlier(at: datetime | None, times: list[datetime]) -> datetime | None:
    """This time, if it is the one of an earlier picture, among those that a phone may show. The two that have just left them
    are good too: a page may have offered them a few minutes ago."""
    return at if at and times and at in (*times[1:], times[-1] - STEP, times[-1] - 2 * STEP) else None


@dataclass(frozen=True)
class Trouble:
    at: float
    why: str
    tries: int  # without an answer, one after the other


def _about(key: tuple) -> tuple:
    """What a question is about: the pictures of a map, its borders, or the time of the last picture."""
    return key[0], None in key


@dataclass(frozen=True)
class Answer:
    """A picture, among those that a phone may show."""

    sky: Sky
    last: bool  # there is none after it
    earlier: datetime | None  # the one before, if there is one
    later: datetime | None  # the one after; None: it is the last one, which has another time a few minutes later


@dataclass(frozen=True)
class Sky:
    """A picture, as EUMETSAT gave it: the clouds, and the lines to draw on them (None: EUMETSAT did not give them)."""

    asked: datetime  # UTC: the time that was asked for
    at: datetime  # the one of the picture: when one is missing, EUMETSAT gives the nearest
    clouds: bytes
    lines: bytes | None


class Satellite:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.on = True
        self._transport, self._clock, self._now = transport, clock, now
        self._client: httpx.AsyncClient | None = None
        self._together = asyncio.Semaphore(TOGETHER)
        self._last: tuple[float, datetime] | None = None  # (when it was asked, the time of the last picture)
        self._kept: dict[tuple, tuple[datetime | None, bytes]] = {}  # (a map, the time asked for; None: its lines) -> its time, its file
        self._failed: dict[tuple, float] = {}  # when a question had no answer
        self._troubles: dict[tuple, Trouble] = {}  # the same for (a map, is it its borders?), and for the time of the last picture
        self._asking: dict[tuple, asyncio.Task[Any]] = {}
        self._followed: dict[Map, None] = {}  # the maps that renew() asks for
        self._left = 0  # how many more there would be without the limit

    async def aclose(self) -> None:
        for task in self._asking.values():
            task.cancel()
        if self._client is not None:
            await self._client.aclose()

    # ----- ahead of the phones ----------------------------------------------------------------------------------------

    def follow(self, maps: Iterable[Map]) -> None:
        """From now on, renew() asks for these ones, the first ones first, and the phones no longer do."""
        wanted = list(dict.fromkeys(maps))
        left = max(0, len(wanted) - MOST_FOLLOWED)
        if left != self._left:
            log.info("maps of the satellite that are asked for only when a phone shows them: %s", left or "none")
        self._left = left
        self._followed = dict.fromkeys(wanted[:MOST_FOLLOWED])

    async def renew(self) -> None:
        """Asks for what the phones may show of the maps that are followed, until PSM has all of it. The maps and the last picture
        may change in the meantime."""
        failed = {True: 0, False: 0}  # of the borders, of the pictures

        async def ask() -> None:
            while self.on and self._followed and (key := self._missing(await self._new_times(), failed)):
                await self._once(key, lambda key=key: self._ask_map(*key))
                failed[None in key] += key not in self._kept

        await asyncio.gather(*(ask() for _ in range(AHEAD_TOGETHER)))

    def _missing(self, times: list[datetime], failed: Mapping[bool, int]) -> tuple | None:
        """What renew() asks for next: the last pictures, then the borders, then the pictures before; and at the end what had no
        answer. A map without an answer waits longer each time. None: nothing now."""
        def may_ask(key: tuple) -> bool:
            if key in self._kept or not self._may_ask(key) or failed[False] >= GIVE_UP or failed[None in key] >= GIVE_UP:
                return False
            trouble = self._troubles.get(_about(key))
            return trouble is None or self._clock() - trouble.at >= min(RETRY_SECONDS * 2 ** (trouble.tries - 1), LONGEST_RETRY_SECONDS)

        order = (*times[:1], None, *times[1:]) if times else ()
        return min(filter(may_ask, ((map, at) for at in order for map in self._followed)),
                   key=lambda key: (_about(key) in self._troubles, key in self._failed), default=None)

    @property
    def problem(self) -> str:
        """Why a question had no answer, the last one that has none yet; "": they all have one."""
        return next((t.why for t in reversed(self._troubles.values()) if self._clock() - t.at < TROUBLE_SECONDS), "")

    # ----- what a phone shows -----------------------------------------------------------------------------------------

    async def look(self, map: Map, at: datetime | None = None) -> Answer | None:
        """The picture of this time, or the last one when a phone may not show it (any more). When EUMETSAT does not give the last
        one, the last that PSM has. None: there is none to show now."""
        if not self.on:
            return None
        times, found = self._times(), None
        older = _earlier(at, times)  # it stays the same when there is a new last one, and nothing takes its place
        newest = self._newest(map) if older is None else None
        if newest and newest.lines and map in self._followed:
            found = newest
        else:
            with contextlib.suppress(TimeoutError):  # the questions go on without this phone
                async with asyncio.timeout(OLD_PHONE_WAIT if newest else PHONE_WAIT):
                    if older is None:
                        times = await self._new_times()
                        older = _earlier(at, times)  # PSM has just started
                    if times:
                        found = await self._sky(map, older or times[0])
        if found is None and times:  # the clouds may be there without the borders
            found = self._kept_sky(map, older or times[0])
        if found is None and older is None:
            found = self._newest(map)
        if found is None:
            return None
        earlier = next((time for time in times if time <= before(found.asked)), None)
        if earlier:
            self._ask_soon(map, earlier)
        later = min((time for time in times[1:] if older and time > older), default=None)
        if older and later is None:  # the phone may want the last one next
            self._ask_soon(map, times[0])
        return Answer(found, older is None, earlier, later)

    async def picture(self, map: Map, at: datetime) -> Sky | None:
        """The one that a page has just shown to a phone: it is there, but after a restart."""
        if not self.on:
            return None
        kept = (map, at) in self._kept
        times = [] if kept else self._times() or await self._new_times()
        if not kept and at not in times[:1] and _earlier(at, times) is None:
            return None
        with contextlib.suppress(TimeoutError):  # the borders may not come
            async with asyncio.timeout(OLD_PHONE_WAIT if kept else PHONE_WAIT):
                return await self._sky(map, at)
        return self._kept_sky(map, at)

    def _times(self) -> list[datetime]:
        """Those that a phone may show, as far as PSM knows. Empty: it does not know them."""
        return shown(self._last[1]) if self._last and self._now() - self._last[1] <= LAST_HOURS else []

    async def _new_times(self) -> list[datetime]:
        """The same, after a question when the last one is too old."""
        if self._last is None or self._clock() - self._last[0] >= FRESH_SECONDS:
            await self._once(("last",), self._ask_last)
        return self._times()

    async def _sky(self, map: Map, at: datetime) -> Sky | None:
        """None: EUMETSAT does not give it."""
        self._kept_sky(map, at)  # used now: what comes in the meantime does not take its place
        await asyncio.gather(*(self._once(key, lambda key=key: self._ask_map(*key))
                               for key in ((map, at), (map, None)) if key not in self._kept))
        return self._kept_sky(map, at)

    def _kept_sky(self, map: Map, at: datetime) -> Sky | None:
        if (map, at) not in self._kept:
            return None
        for key in ((map, None), (map, at)):  # the last ones that are used are the last ones that leave the memory
            if key in self._kept:
                self._kept[key] = self._kept.pop(key)
        its_time, clouds = self._kept[(map, at)]
        return Sky(at, its_time or at, clouds, self._kept.get((map, None), (None, None))[1])

    def _newest(self, map: Map) -> Sky | None:
        times = [at for kept, at in self._kept if kept == map and at and self._now() - at <= LAST_HOURS]
        return self._kept_sky(map, max(times)) if times else None

    def _ask_soon(self, map: Map, at: datetime) -> None:
        """The phone may want this one next: it is asked now, and nobody waits for it."""
        if (map, at) not in self._kept and self._may_ask((map, at)):
            self._start((map, at), lambda: self._ask_map(map, at))

    # ----- the questions ----------------------------------------------------------------------------------------------

    def _may_ask(self, key: tuple) -> bool:
        return key not in self._asking and not (key in self._failed and self._clock() - self._failed[key] < RETRY_SECONDS)

    def _start(self, key: tuple, ask: Callable[[], Awaitable[None]]) -> asyncio.Task[Any]:
        task = self._asking[key] = asyncio.ensure_future(ask())
        task.add_done_callback(lambda done: self._asked(key, done))
        return task

    async def _once(self, key: tuple, ask: Callable[[], Awaitable[None]]) -> None:
        """The phones that ask together wait for one question, which goes on when they no longer wait."""
        task = self._asking.get(key) or (self._start(key, ask) if self._may_ask(key) else None)
        if task is not None:
            await asyncio.wait({task})

    def _asked(self, key: tuple, task: asyncio.Task[Any]) -> None:
        del self._asking[key]
        if task.cancelled():
            return
        now, problem, before = self._clock(), task.exception(), self._troubles
        self._failed = {other: at for other, at in self._failed.items() if other != key and now - at < TROUBLE_SECONDS}
        self._troubles = {about: t for about, t in before.items() if about != _about(key) and now - t.at < TROUBLE_SECONDS}
        if problem is None:
            if before and not self._troubles:
                log.info("EUMETSAT answers again")
            return
        why = str(problem) if isinstance(problem, SatelliteError) else "a question to EUMETSAT stopped"
        if why not in (t.why for t in before.values()):  # each one is written once
            log.warning("%s", why, exc_info=None if isinstance(problem, SatelliteError) else problem)
        self._failed[key] = now
        self._troubles[_about(key)] = Trouble(now, why, before[_about(key)].tries + 1 if _about(key) in before else 1)

    async def _ask(self, url: str, params: dict[str, Any]) -> httpx.Response:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT, connect=CONNECT_TIMEOUT), transport=self._transport,
                                             headers={"User-Agent": "voice-psm"})
        try:
            async with self._together, asyncio.timeout(TIMEOUT), self._client.stream(
                    "GET", url, params={"service": "WMS", "version": "1.3.0", **params}) as answer:
                data = b""
                async for piece in answer.aiter_bytes():
                    data += piece
                    if len(data) > LARGEST_ANSWER:
                        raise SatelliteError("EUMETSAT's answer is too large")
        except (httpx.HTTPError, TimeoutError) as err:
            raise SatelliteError(f"EUMETSAT does not answer ({type(err).__name__})") from None
        if answer.status_code != 200:
            raise SatelliteError(f"EUMETSAT refuses the question: HTTP {answer.status_code}")
        return httpx.Response(200, headers={"warning": answer.headers.get("warning", "")}, content=data)

    async def _ask_last(self) -> None:
        answer = await self._ask(LAYER, {"request": "GetCapabilities"})
        # <Dimension name="time" default="2026-12-30T12:10:00Z" ...>: read as a text, the XML of others is not trusted
        found = re.search(r'<Dimension name="time" default="(\d{4}-\d\d-\d\dT\d\d:\d\d):\d\d(?:\.\d+)?Z"', answer.text)
        try:
            at = datetime.fromisoformat(found[1]).replace(tzinfo=UTC) if found else None
        except ValueError:
            at = None
        if at is None:
            raise SatelliteError("EUMETSAT's answer is not understood")
        self._last = (self._clock(), at)

    async def _ask_map(self, map: Map, at: datetime | None) -> None:
        width, height = map.page
        params = {"request": "GetMap", "crs": "EPSG:3857", "bbox": map.box, "width": width * FINE, "height": height * FINE}
        if at is None:
            params |= {"layers": LINES, "styles": "whitelines,whitelines", "format": "image/png", "transparent": "true"}
        else:
            params |= {"layers": CLOUDS, "styles": "", "format": "image/jpeg", "time": f"{at:%Y-%m-%dT%H:%M}:00.000Z"}
        answer = await self._ask(MAPS, params)
        if not await asyncio.to_thread(_whole, answer.content, "JPEG" if at else "PNG", (width * FINE, height * FINE)):
            raise SatelliteError("EUMETSAT's answer is not the picture")  # an error in XML with HTTP 200, a file that is cut
        nearest = re.search(r"time=(\d{4}-\d\d-\d\dT\d\d:\d\d)", answer.headers["warning"]) if at else None
        self._forget()
        self._kept[(map, at)] = (datetime.fromisoformat(nearest[1]).replace(tzinfo=UTC) if nearest else at, answer.content)

    def _forget(self) -> None:
        """Makes room: the pictures that no phone may show any more, then those of the maps that are not followed, the ones
        that were not used for the longest time first."""
        last = self._last[1] if self._last else self._now()
        for key in [key for key in self._kept if key[1] and (
                key[1] < last - LAST_HOURS - AN_HOUR or key[1] < last - AN_HOUR and _half_hour(key[1]) != key[1])]:
            del self._kept[key]
        others = [key for key in self._kept if key[0] not in self._followed]
        for key in others[:max(0, len(others) - MOST_KEPT + 1)]:
            del self._kept[key]
