"""The weather, from Open-Meteo (https://open-meteo.com/): the forecast of a place, and the places that have a name.

One question per place and per half hour, however many phones show it: the answer has the drawing of the weather and its graphs.
The places that a phone may open are asked ahead (ahead.py): the phone gets what is there, and does not wait. When Open-Meteo does
not answer, it is asked again every two minutes at most, and the last forecast is given for a while, with its time. The forecasts are in memory only: a restart loses them. Open-Meteo receives the name typed on a service's
page, then the position of the place, rounded to a kilometer or so: nothing about a phone or a person.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)

ANSWERS = {  # the same service: without a key, for a use that is not commercial; with one, for its customers
    False: "https://api.open-meteo.com/v1/forecast",
    True: "https://customer-api.open-meteo.com/v1/forecast",
}
PLACES = "https://geocoding-api.open-meteo.com/v1/search"

FRESH_SECONDS = 1800  # younger than this, a forecast is given as it is
OLDEST_SECONDS = 6 * 3600  # older than this, it is not given any more
RETRY_SECONDS = 120  # after a question without an answer
PHONE_WAIT = 4.0  # what a phone waits for a new forecast when there is one to show
TIMEOUT = 8.0  # of a whole question
CONNECT_TIMEOUT = 5.0  # of its beginning
DAYS = 4  # today and the next three
HOURS = 48  # of the graphs, from the present one
MOST_PLACES = 10  # of one search
MOST_KEPT = 500  # forecasts and searches kept in memory

# The codes of the World Meteorological Organization that Open-Meteo uses. phone/texts.py has the words of each kind,
# pictures.py its drawing.
KINDS = {
    0: "clear", 1: "clear", 2: "partly", 3: "cloudy", 45: "fog", 48: "fog", 51: "drizzle", 53: "drizzle", 55: "drizzle",
    56: "ice", 57: "ice", 61: "rain", 63: "rain", 65: "rain", 66: "ice", 67: "ice", 71: "snow", 73: "snow", 75: "snow",
    77: "snow", 80: "showers", 81: "showers", 82: "showers", 85: "snow", 86: "snow", 95: "storm", 96: "storm", 97: "storm",
    99: "storm",
}


class WeatherError(Exception):
    """Open-Meteo cannot say: the text is a sentence without its full stop."""


@dataclass(frozen=True)
class Options:
    on: bool = True
    fahrenheit: bool = False
    key: str = ""  # of a customer of Open-Meteo


@dataclass(frozen=True)
class Place:
    id: int  # Open-Meteo's (GeoNames')
    name: str
    region: str
    country: str
    latitude: float
    longitude: float

    @property
    def words(self) -> str:
        """"Lyon, Auvergne-Rhône-Alpes, France"."""
        return ", ".join(dict.fromkeys(part for part in (self.name, self.region, self.country) if part))

    def dump(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> Place:
        return cls(**data)


@dataclass(frozen=True)
class Day:
    date: date
    kind: str
    low: int
    high: int


@dataclass(frozen=True)
class Hour:
    """A value that Open-Meteo does not know is None."""

    time: datetime  # of the place, without a time zone
    daylight: bool
    temperature: float | None
    rain: float | None  # and snow, in water, during the hour that ends at this time
    wind: float | None
    gusts: float | None


@dataclass(frozen=True)
class Forecast:
    asked_at: datetime  # UTC
    temperature: int
    kind: str  # a value of KINDS; "": a code that is not known
    daylight: bool
    days: tuple[Day, ...]  # the first one is today
    fahrenheit: bool = False  # and miles and inches
    hours: tuple[Hour, ...] = ()  # the first one is the present one

    @property
    def unit(self) -> str:
        return "°F" if self.fahrenheit else "°C"

    @property
    def rain_unit(self) -> str:
        return "in" if self.fahrenheit else "mm"

    @property
    def wind_unit(self) -> str:
        return "mph" if self.fahrenheit else "km/h"


class Weather:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.options = Options()
        self.problem = ""  # why the last question had no answer; "" when it had one
        self._transport, self._clock = transport, clock
        self._client: httpx.AsyncClient | None = None
        self._forecasts: dict[tuple, tuple[float, Forecast]] = {}
        self._failed: dict[tuple, float] = {}  # when the last question had no answer
        self._asking: dict[tuple, asyncio.Task[Forecast]] = {}
        self._places: dict[tuple[str, str], tuple[float, list[Place]]] = {}
        self._followed: dict[tuple[float, float], None] = {}  # the positions that renew() asks for

    async def aclose(self) -> None:
        for task in self._asking.values():
            task.cancel()
        if self._client is not None:
            await self._client.aclose()

    async def _ask(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        """The answer. Neither the log nor the message holds the address: it may have the customer's key."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT, connect=CONNECT_TIMEOUT), transport=self._transport,
                                             headers={"User-Agent": "voice-psm"})
        try:
            async with asyncio.timeout(TIMEOUT):  # httpx's own limits are for each piece of an answer
                answer = await self._client.get(url, params=params)
            data = answer.json()
            if not isinstance(data, dict):
                raise ValueError
        except (httpx.HTTPError, TimeoutError) as err:
            raise self._no_answer(f"Open-Meteo does not answer ({type(err).__name__})") from None
        except ValueError:
            raise self._no_answer(f"Open-Meteo's answer is not understood (HTTP {answer.status_code})") from None
        if answer.status_code != 200:
            reason = str(data.get("reason") or f"HTTP {answer.status_code}")[:200]
            raise self._no_answer(f"Open-Meteo refuses the question: {reason}")
        return data

    def _understood(self) -> None:
        """The answer was read."""
        if self.problem:
            log.info("Open-Meteo answers again")
        self.problem = ""

    def _no_answer(self, why: str) -> WeatherError:
        if self.problem != why:
            log.warning("%s", why)
        self.problem = why
        return WeatherError(why)

    # ----- the places -------------------------------------------------------------------------------------------------

    async def places(self, name: str, language: str = "en") -> list[Place]:
        """The places with this name, the best known first. Raises WeatherError."""
        key = (name.casefold(), language)
        kept = self._places.get(key)
        if kept is not None and self._clock() - kept[0] < FRESH_SECONDS:
            return kept[1]
        data = await self._ask(PLACES, {"name": name, "count": MOST_PLACES, "language": language, "format": "json"})
        try:
            found = [Place(int(one["id"]), str(one["name"]), str(one.get("admin1") or ""), str(one.get("country") or ""),
                           float(one["latitude"]), float(one["longitude"])) for one in data.get("results") or ()]
        except (KeyError, TypeError, ValueError):
            raise self._no_answer("Open-Meteo's answer is not understood") from None
        self._understood()
        _keep(self._places, key, (self._clock(), found))
        return found

    # ----- the forecasts ----------------------------------------------------------------------------------------------

    def follow(self, places: Iterable[Place]) -> None:
        """From now on, renew() asks for these ones, and the phones no longer do."""
        self._followed = dict.fromkeys(_position(place) for place in places)

    async def renew(self) -> None:
        """Asks for the forecasts that are followed and that are missing or old, one after the other. After a question without an
        answer, the others wait for the next time: they come first then."""
        def failed(position: tuple[float, float]) -> float:
            return self._failed.get((*position, self.options.fahrenheit), -math.inf)

        for position in sorted(self._followed, key=failed):
            options = self.options
            key = (*position, options.fahrenheit)
            if not options.on:
                return
            if self._age(key) < FRESH_SECONDS or not self._may_ask(key):
                continue
            task = self._start(key, options)
            await asyncio.wait({task})
            if task.cancelled() or task.exception() is not None:
                return

    async def forecast(self, place: Place) -> Forecast | None:
        """None: there is none to show now."""
        options = self.options
        if not options.on:
            return None
        key = (*_position(place), options.fahrenheit)
        age = self._age(key)
        old = self._forecasts[key][1] if age < OLDEST_SECONDS else None
        if age < (OLDEST_SECONDS if key[:2] in self._followed else FRESH_SECONDS):
            return old
        task = self._asking.get(key)  # the phones that ask together wait for one question
        if task is None:
            if not self._may_ask(key):
                return old
            task = self._start(key, options)
        # The question goes on when this phone no longer waits for it.
        await asyncio.wait({task}, timeout=PHONE_WAIT if old else TIMEOUT + 1)
        if not task.done() or task.cancelled():
            return old
        try:
            return task.result()
        except WeatherError:
            return old

    def _age(self, key: tuple) -> float:
        """Of a forecast, in seconds; without end when there is none."""
        return self._clock() - self._forecasts[key][0] if key in self._forecasts else math.inf

    def _may_ask(self, key: tuple) -> bool:
        return key not in self._asking and not (key in self._failed and self._clock() - self._failed[key] < RETRY_SECONDS)

    def _start(self, key: tuple, options: Options) -> asyncio.Task[Forecast]:
        task = self._asking[key] = asyncio.create_task(self._new_forecast(key, options))
        task.add_done_callback(lambda done: self._asked(key, done))
        return task

    def _asked(self, key: tuple, task: asyncio.Task[Forecast]) -> None:
        del self._asking[key]
        if not task.cancelled() and task.exception() is not None:
            _keep(self._failed, key, self._clock())

    async def _new_forecast(self, key: tuple, options: Options) -> Forecast:
        latitude, longitude, _unit = key
        params: dict[str, Any] = {
            "latitude": latitude, "longitude": longitude, "current": "temperature_2m,weather_code,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min", "timezone": "auto", "forecast_days": DAYS,
            "hourly": "is_day,temperature_2m,precipitation,wind_speed_10m,wind_gusts_10m", "forecast_hours": HOURS,
            "temperature_unit": "celsius", "precipitation_unit": "mm", "wind_speed_unit": "kmh",
        }
        if options.fahrenheit:
            params |= {"temperature_unit": "fahrenheit", "precipitation_unit": "inch", "wind_speed_unit": "mph"}
        if options.key:
            params["apikey"] = options.key
        data = await self._ask(ANSWERS[bool(options.key)], params)
        try:
            current, daily, hourly = data["current"], data["daily"], data["hourly"]
            days = tuple(Day(date.fromisoformat(day), KINDS.get(int(code), ""), round(low), round(high)) for day, code, low, high in
                         zip(daily["time"], daily["weather_code"], daily["temperature_2m_min"], daily["temperature_2m_max"],
                             strict=True))[:DAYS]
            clock = _clock_of(data)
            hours = tuple(Hour(clock(datetime.fromisoformat(at)), bool(light), *map(_measure, values)) for at, light, *values in
                          zip(hourly["time"], hourly["is_day"], hourly["temperature_2m"], hourly["precipitation"],
                              hourly["wind_speed_10m"], hourly["wind_gusts_10m"], strict=True))[:HOURS]
            if not days or not hours:
                raise ValueError
            forecast = Forecast(datetime.now(UTC), round(current["temperature_2m"]), KINDS.get(int(current["weather_code"]), ""),
                                bool(current["is_day"]), days, options.fahrenheit, hours)
        except (KeyError, TypeError, ValueError):
            raise self._no_answer("Open-Meteo's answer is not understood") from None
        self._understood()
        _keep(self._forecasts, key, (self._clock(), forecast))
        self._failed.pop(key, None)
        return forecast


def _position(place: Place) -> tuple[float, float]:
    """What Open-Meteo receives of a place: to a kilometer or so."""
    return round(place.latitude, 2), round(place.longitude, 2)


def _clock_of(data: Mapping[str, Any]) -> Callable[[datetime], datetime]:
    """From an hour of an answer to the one that the clocks of the place show. Open-Meteo counts all of them with the difference
    to UTC of now: they are an hour wrong after a change to summer or winter time."""
    try:
        zone, now = ZoneInfo(data["timezone"]), timedelta(seconds=int(data["utc_offset_seconds"]))
    except (KeyError, ValueError, OSError):  # a time zone that this server does not know
        return lambda at: at
    return lambda at: (at - now).replace(tzinfo=UTC).astimezone(zone).replace(tzinfo=None)


def _measure(value: Any) -> float | None:
    return None if value is None else float(value)


def _keep(kept: dict, key: Any, value: Any) -> None:
    kept.pop(key, None)
    kept[key] = value
    if len(kept) > MOST_KEPT:
        del kept[next(iter(kept))]  # the oldest
