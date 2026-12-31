"""The pages of the phones. Apache maps http://<host>/psm/phone/... (port 80) to /phone/... here.

    GET /phone/menu/<id>?name=SEP...            a menu, in the richest form that the phone's model accepts
    GET /phone/menu/<id>?name=SEP...&list=1     the same menu as a list, whatever its kind
    GET /phone/service/<id>?name=SEP...         a service
    GET /phone/service/<id>?name=SEP...&view=hours   another page of the weather than its first one: days, hours, wind or satellite
    GET /phone/service/<id>?name=SEP...&view=satellite&at=202612301130&around=500   the satellite's picture of this time (UTC), so
                                                many kilometers around the city; without them, the last one, at the distance of the
                                                service
    GET /phone/picture/menu/<id>?name=SEP...    the picture of a menu, for the phone's model
    GET /phone/picture/service/<id>?name=SEP... the picture of a service: a page of the weather; or a picture that was uploaded
    GET /phone/icon/<key>                       an icon of the menus

A phone has no password. Three checks take its place, for the pictures too:
- the request says which phone it is from (name=): a phone writes its own name there;
- it comes from the address that CUCM shows for this phone (voiceapps_client.phones);
- the menu or the service was chosen for this phone in PSM, or a menu that was chosen for it leads there; or the phone is
  subscribed to the service in CUCM (cucm/services.py).

A page is always answered in HTTP 200 with an XML object, the refusals too: a phone shows nothing useful for an HTTP error. The
log says why, the phone does not. A picture that is refused, and an address that PSM never gave, are a 404.

A phone keeps the pages that it loaded, and its key "Exit" (or "Back") opens the last one again. A page that is already
expired when it is loaded is not kept: only the menus are, so "Exit" goes from a service to its menu, then to the menu before.

A page that says "not now" is asked for again by the phone itself, as the weather is: a phone that shows the weather all day
long comes back to it.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from itertools import pairwise
from typing import TYPE_CHECKING
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route
from voiceapps_client.phones import Phone, Verdict, parse_ip
from voiceapps_client.texts import when

from voicepsm import graphs, models, pictures
from voicepsm.cucm.services import PREFIX
from voicepsm.models import Model, Size, page_of
from voicepsm.phone import xml
from voicepsm.phone.texts import TEXTS
from voicepsm.phone.xml import Item, SoftKey
from voicepsm.satellite import CREDIT, Map
from voicepsm.store import Catalog, Menu, Service
from voicepsm.templates import DISTANCES, VIEWS, View, views
from voicepsm.weather import Day, Forecast, Hour, Place

if TYPE_CHECKING:
    from voicepsm.server import State

log = logging.getLogger(__name__)

RECORDS = ("menu", "service")
NAME = re.compile(r"[A-Za-z0-9._-]{1,50}")
VALUE = re.compile(r"[a-z0-9]{1,12}")  # of these:
VALUES = ("list", "view", "at", "around")
TIME = "%Y%m%d%H%M"  # of at=, UTC
EXPIRED = {"Expires": "Sat, 01 Jan 2000 00:00:00 GMT"}  # the 8800 want a date after 1970
# The places of the softkeys. On the menus of a 7900, the phone's own "Select" and "Exit" have them. The 8900 and 9900 put their
# own "Exit" first; the guide does not say whether they follow the places that a page asks for.
FIRST, SECOND, LAST = 1, 2, 3
WIDER, CLOSER = 4, 5  # after "Exit": they are used less than the two first ones, which go back and forth in time
OTHER_VIEWS = (FIRST, SECOND, 4)  # of the pages of the weather, but the first one: so four keys are enough, and most models show four

# What a phone says of itself: written in the log once per phone, to compare it with Cisco's guides.
PHONE_HEADERS = ("x-ciscoipphonemodelname", "x-ciscoipphonedisplay", "x-ciscoipphonesdkversion", "accept-charset", "user-agent")
MOST_SEEN = 10_000
MOST_MADE = 200  # pictures kept in memory as the phones receive them, 50 KB or so each
AGAIN = VIEWS[0].refresh  # seconds after which a page that says "not now" is asked for again

TITLES = {"denied": "denied_title", "gone": "gone_title", "starting": "wait_title", "no_address": "wait_title"}


class Asked:
    """A request that was accepted: who asks, and how to answer."""

    def __init__(self, state: State, phone: Phone, catalog: Catalog) -> None:
        self.state, self.phone, self.catalog = state, phone, catalog
        self.model: Model = models.of(phone.model)
        self.latin = models.latin_only(phone.model, phone.locale)
        self.words = TEXTS[state.language(phone)]

    def url(self, path: str, **more: object) -> str:
        return _url(self.state, path, self.phone.name, **more)

    def of(self, ref: str) -> str:
        """The address of a menu or of a service."""
        return self.url(ref.replace(":", "/"))

    def said(self, text: str) -> str:
        """A text that somebody typed, as this model can show it."""
        return xml.latin(text) if self.latin else text


class PhoneViews:
    def __init__(self, state: State) -> None:
        self.state = state
        self._seen: set[str] = set()
        self._made: dict[tuple, bytes] = {}  # (a picture's number, never given again; the model; the page; the numbers on it)

    def routes(self) -> list[Route]:
        return [
            Route("/phone/{kind:str}/{id:number}", self.page),
            Route("/phone/picture/{kind:str}/{id:number}", self.picture),
            Route("/phone/icon/{key:str}", self.icon),
        ]

    # ----- who asks ---------------------------------------------------------------------------------------------------

    async def _guard(self, request: Request, ref: str) -> Asked | Response:
        """The phone and what PSM holds; or the refusal to send."""
        name = request.query_params.get("name", "")
        phones = self.state.phones
        phone = phones.get(name) if NAME.fullmatch(name) else None
        words = TEXTS[self.state.language(phone)]
        if not NAME.fullmatch(name) or not name.upper().startswith(PREFIX):
            log.warning("refused %s: %r is not the name of a phone", ref, name[:60])
            return _message(words, "denied")
        # Apache alone reaches the socket, and adds the address that the request came from: the last one.
        forwarded = parse_ip(",".join(request.headers.getlist("x-forwarded-for")).rpartition(",")[2])
        verdict = await phones.verify(name, str(forwarded or ""))
        phone = phones.get(name)
        same = {key: value for key, value in request.query_params.items() if key in VALUES and VALUE.fullmatch(value)}
        again = _refresh(_url(self.state, ref.replace(":", "/"), name, **same))  # with "not now": the phone asks by itself
        if verdict is Verdict.NO_DATA:
            log.warning("%s asked for %s: Voice Apps has not said yet where the phones are", name, ref)
            return _message(words, "no_address" if phones.ready else "starting", headers=again)
        if not verdict.allowed or phone is None:
            log.warning("refused %s to %s, from %s: %s", ref, name, forwarded, verdict.value)
            return _message(words, "denied")
        self._log_headers(phone, request)
        catalog = await asyncio.to_thread(self.state.store.catalog)
        asked = Asked(self.state, phone, catalog)
        if ref in self.state.opened_by(catalog, name):
            return asked
        if catalog.get(ref) is None:
            log.info("%s asked for %s, which no longer exists", name, ref)
            return _message(asked.words, "gone")
        why = "it was not chosen for this phone"
        if ref.startswith("service:"):  # a menu is never in CUCM's list of services
            problem = await self.state.cucm.ask_again()
            if ref in self.state.opened_by(catalog, name):  # subscribed since the last reading
                return asked
            why += (f", and PSM does not know whether the phone is subscribed to it in CUCM: {problem}" if problem else
                    ", and the phone is not subscribed to it in CUCM")
        log.warning("refused %s to %s: %s", ref, name, why)
        if ref.startswith("service:") and not self.state.cucm.reading.at:  # nothing is known of the subscriptions: it may be allowed
            return _message(asked.words, "starting", headers=again)
        return _message(asked.words, "denied")

    def _log_headers(self, phone: Phone, request: Request) -> None:
        if phone.name in self._seen or len(self._seen) >= MOST_SEEN:
            return
        self._seen.add(phone.name)
        said = ", ".join(f"{h}={request.headers[h][:80]!r}" for h in PHONE_HEADERS if h in request.headers)
        log.info("%s (%s in CUCM) says: %s", phone.name, phone.model, said or "nothing about itself")

    # ----- the pages --------------------------------------------------------------------------------------------------

    async def page(self, request: Request) -> Response:
        kind, id = request.path_params["kind"], request.path_params["id"]
        if kind not in RECORDS:
            return PlainTextResponse("no such page", 404)
        ref = f"{kind}:{id}"
        asked = await self._guard(request, ref)
        if isinstance(asked, Response):
            return asked
        record = asked.catalog.get(ref)
        if isinstance(record, Menu):
            return self._menu(asked, record, as_list="list" in request.query_params)
        if record.template == "weather":
            return await self._weather(asked, record, request)
        return self._service(asked, record)

    def _menu(self, asked: Asked, menu: Menu, *, as_list: bool) -> Response:
        title = asked.said(menu.title or menu.name)
        items = []
        for entry in menu.entries:
            opens = asked.catalog.get(entry.opens)
            items.append((entry, Item(asked.said(entry.text or opens.name), asked.of(entry.opens))))
        if not items:
            return _message(asked.words, "empty", title)
        zones = zones_of(menu)
        if menu.kind == "picture" and menu.picture and zones and asked.model.pictures and not as_list:
            return self._picture_menu(asked, menu, title, [item for _entry, item in items])
        if menu.kind == "icons" and asked.model.icons and len(items) <= xml.MAX_RICH_ENTRIES:
            keys = list(dict.fromkeys(entry.icon or pictures.BLANK_ICON for entry, _item in items))
            if keys != [pictures.BLANK_ICON]:
                rich = [Item(item.name, item.url, keys.index(entry.icon or pictures.BLANK_ICON)) for entry, item in items]
                icons = [f"{self.state.config.phone_base_url}/icon/{key}" for key in keys]
                return _xml(xml.icon_menu(title, "", rich, icons))
        # The list of a picture is not kept by the phone: "Exit" goes back to the picture.
        return _xml(xml.menu(title, "", [item for _entry, item in items]), kept=not as_list)

    def _picture_menu(self, asked: Asked, menu: Menu, title: str, items: list[Item]) -> Response:
        """A menu on a picture. It is chosen with a finger only: the other models see the numbers of the entries on the
        picture, and have the same numbers in the list that their first softkey opens."""
        words, model = asked.words, asked.model
        page, wide = page_of(model, menu.wide)
        url = asked.url(f"picture/menu/{menu.id}", v=menu.picture)
        keys = [SoftKey(words["list"], asked.url(f"menu/{menu.id}", list=1), FIRST), SoftKey(words["exit"], "SoftKey:Exit", LAST)]
        if not model.touch:
            return _xml(xml.picture(title, "", url, keys, wide))
        size = asked.catalog.pictures[menu.picture]
        touched = [Item(items[number - 1].name, items[number - 1].url, zone=pictures.on_page(zone, (size.width, size.height), page))
                   for number, zone in zones_of(menu)]
        return _xml(xml.picture_menu(title, words["touch"], url, touched, keys, wide))

    def _service(self, asked: Asked, service: Service) -> Response:
        words, title = asked.words, asked.said(service.name)
        text = asked.said(str(service.fields.get("text", "")))
        if service.template == "picture" and asked.model.pictures and service.picture:
            _page, wide = page_of(asked.model, bool(service.fields.get("wide")))
            url = asked.url(f"picture/service/{service.id}", v=service.picture)
            return _xml(xml.picture(title, "", url, [SoftKey(words["exit"], "SoftKey:Exit", FIRST)], wide), kept=False)
        return _xml(xml.text(title, "", text or words["no_picture"], [SoftKey(words["exit"], "SoftKey:Exit", FIRST)]), kept=False)

    async def _weather(self, asked: Asked, service: Service, request: Request) -> Response:
        words, title, model = asked.words, asked.said(service.name), asked.model
        pages = Pages(asked, service)
        if not pages.views:
            return _xml(xml.text(title, "", words["no_picture"], [SoftKey(words["exit"], "SoftKey:Exit", FIRST)]), kept=False)
        view = pages.view(request) or pages.views[0]  # the page is no longer one of them: the first one takes its place
        if view.key == "satellite":
            return await self._satellite(asked, service, title, pages, view, request)
        again, keys = _refresh(pages.address(view), view.refresh), pages.keys(view)  # the phone asks again for the page that it shows
        forecast = await self.state.weather.forecast(Place.load(service.fields["place"]))
        if forecast is None:
            return _message(words, "no_weather", title, headers=again, keys=keys)
        # The time of the forecast, and who made it: the licence of Open-Meteo asks for its name.
        prompt = f"Open-Meteo.com, {self._hour(forecast.asked_at)}"
        if model.pictures:
            _page, wide = page_of(model, service.fields["wide"])
            url = asked.url(f"picture/service/{service.id}", view=view.key, v=round(forecast.asked_at.timestamp()))
            body = xml.picture(title, prompt, url, keys, wide)
        else:
            lines = [line for line in LINES[view.key](forecast, words) if line] or [words["no_weather"]]
            if model.one_line:  # else the name of the service is not shown
                lines, prompt = [*lines, prompt], ""
            body = xml.text(title, prompt, "\n".join(lines), keys)
        return _xml(body, kept=False, headers=again)

    async def _satellite(self, asked: Asked, service: Service, title: str, pages: Pages, view: View, request: Request) -> Response:
        words, around, at = asked.words, around_of(request, service), time_of(request)
        page, wide = page_of(asked.model, service.fields["wide"])
        found = await self.state.satellite.look(Map.of(Place.load(service.fields["place"]), around, page), at)
        distance = {} if around == int(service.fields["around"]) else {"around": around}
        # An old picture gives way to the last one, at the same distance.
        again = _refresh(pages.address(view, **distance), view.refresh)
        # Its softkeys are all taken: the way out is the first page of the weather, when it has others.
        first = pages.views[0]
        out = SoftKey(words["exit"], "SoftKey:Exit", LAST) if first is view else SoftKey(pages.name(first), pages.address(first), LAST)
        if found is None:
            return _message(words, "no_satellite", title, headers=again, keys=[out])

        def opens(key: str, position: int, at: datetime | None, around: int = around) -> SoftKey:
            return SoftKey(words[key], pages.address(view, **({"at": f"{at:{TIME}}"} if at else {}), around=around), position)

        now = None if found.last else found.sky.asked  # of the last picture, the zoom shows the last one too
        keys = [opens("earlier", FIRST, found.earlier)] if found.earlier else []
        keys += [SoftKey(words["update"], "SoftKey:Update", SECOND) if found.last else opens("later", SECOND, found.later), out]
        keys += [opens(key, position, now, other) for key, position, other in (
            ("wider", WIDER, next((d for d in DISTANCES if d > around), 0)),
            ("closer", CLOSER, next((d for d in reversed(DISTANCES) if d < around), 0))) if other]
        url = asked.url(f"picture/service/{service.id}", view=view.key, at=f"{found.sky.asked:{TIME}}", around=around)
        return _xml(xml.picture(title, f"{CREDIT}, {self._hour(found.sky.at)}", url, keys, wide), kept=False, headers=again)

    def _hour(self, at: datetime) -> str:
        """In Voice Apps' time zone."""
        return when(at.isoformat(), self._zone()).split()[1]

    def _zone(self) -> ZoneInfo | None:
        """Voice Apps' time zone; None: the server's."""
        try:
            return ZoneInfo(self.state.settings.timezone) if self.state.settings.timezone else None
        except (KeyError, ValueError):
            return None

    # ----- the pictures -----------------------------------------------------------------------------------------------

    async def picture(self, request: Request) -> Response:
        kind, id = request.path_params["kind"], request.path_params["id"]
        if kind not in RECORDS:
            return PlainTextResponse("no picture", 404)
        asked = await self._guard(request, f"{kind}:{id}")
        if isinstance(asked, Response):  # a phone shows no text in the place of a picture: the log says why
            return PlainTextResponse("no picture", 404)
        record = asked.catalog.get(f"{kind}:{id}")
        if isinstance(record, Service) and record.template == "weather":
            return await self._weather_picture(asked, record, request)
        if record is None or not record.picture or not asked.model.pictures:
            return PlainTextResponse("no picture", 404)
        wide = record.wide if isinstance(record, Menu) else bool(record.fields.get("wide"))
        page, _wide = page_of(asked.model, wide)
        numbers = tuple(zones_of(record)) if isinstance(record, Menu) and not asked.model.touch else ()
        key = (record.picture, asked.model, page, numbers)
        if key not in self._made:
            kept = await asyncio.to_thread(self.state.store.picture, record.picture)
            if kept is None:  # another one took its place just now
                return PlainTextResponse("no picture", 404)
            made = await asyncio.to_thread(pictures.for_phone, kept[1], asked.model, page, numbers)
            if len(self._made) >= MOST_MADE:
                self._made.pop(next(iter(self._made)), None)
            self._made[key] = made
            return _png(made)
        return _png(self._made[key])

    async def _weather_picture(self, asked: Asked, service: Service, request: Request) -> Response:
        """The one of a page that the service has: no other one is given."""
        view, model, place = Pages(asked, service).view(request), asked.model, Place.load(service.fields["place"])
        page, _wide = page_of(model, service.fields["wide"])
        if view is None or not model.pictures or page is None:
            return PlainTextResponse("no picture", 404)
        if view.key != "satellite":
            forecast = await self.state.weather.forecast(place)
            if forecast is None:
                return PlainTextResponse("no picture", 404)
            return _png(await asyncio.to_thread(_drawing, view, place, forecast, asked.words, model, page))
        at, shown = time_of(request), Map.of(place, around_of(request, service), page)
        sky = await self.state.satellite.picture(shown, at) if at else None
        if sky is None:
            return PlainTextResponse("no picture", 404)
        try:
            return _png(await asyncio.to_thread(pictures.satellite, sky, self._hour(sky.at), place.name, shown.point(place), shown.scale,
                                                model, page))
        except pictures.PictureError as problem:
            log.warning("EUMETSAT's picture of %s: %s", at, problem)
            return PlainTextResponse("no picture", 404)

    async def icon(self, request: Request) -> Response:
        """The same for every phone, and nothing of anybody: no check."""
        key = request.path_params["key"]
        if key != pictures.BLANK_ICON and key not in pictures.ICONS:
            return PlainTextResponse("no such icon", 404)
        return _png(pictures.blank_icon() if key == pictures.BLANK_ICON else pictures.icon(key))


class Pages:
    """The pages of a weather service on a phone, and how the softkeys lead from one to the others."""

    def __init__(self, asked: Asked, service: Service) -> None:
        self.asked, self.service = asked, service
        self.views = views(service.fields, asked.model.pictures)

    def view(self, request: Request) -> View | None:
        """The page that is asked for: the first one when the address names none. None: this service does not have it."""
        asked = request.query_params  # a time and a distance are only the satellite's: a phone may have its address as a first page
        key = asked.get("view") or ("satellite" if "at" in asked or "around" in asked else "")
        return next((view for view in self.views if view.key == key), None) if key else next(iter(self.views), None)

    def address(self, view: View, **more: object) -> str:
        """The first page has the address of the service alone: the one that the menus and CUCM have."""
        return self.asked.url(f"service/{self.service.id}", **({} if view is self.views[0] else {"view": view.key}), **more)

    def name(self, view: View) -> str:
        """Of the softkey that opens it."""
        return self.asked.words[view.softkey if self.asked.model.pictures else view.as_text]

    def keys(self, shown: View) -> list[SoftKey]:
        """One for each other page, always at the same place: the one of the page that is shown opens the first page."""
        first, *others = self.views
        opens = [(first if view is shown else view, place) for view, place in zip(others, OTHER_VIEWS, strict=False)]
        keys = [SoftKey(self.name(view), self.address(view), place) for view, place in opens]
        leave = SoftKey(self.asked.words["exit"], "SoftKey:Exit", LAST if keys else FIRST)
        return sorted([*keys, leave], key=lambda key: key.position)


def _drawing(view: View, place: Place, forecast: Forecast, words: dict, model: Model, page: Size) -> bytes:
    """The weather, or one of its graphs, for the phone that asks."""
    if view.key == "hours":
        return graphs.temperature(forecast, graphs.GraphWords(place.name, (words["temperature"], words["water"]), words["days"]), model, page)
    if view.key == "wind":
        return graphs.wind(forecast, graphs.GraphWords(place.name, (words["wind"], words["gusts"]), words["days"]), model, page)
    days = tuple(words["days"][day.date.weekday()] for day in forecast.days)
    return pictures.weather(forecast, pictures.WeatherWords(place.name, words.get(forecast.kind, ""), days), model, page)


# ----- answers --------------------------------------------------------------------------------------------------------


def time_of(request: Request) -> datetime | None:
    """Of the satellite's picture that is asked for. None: the last one."""
    at = request.query_params.get("at", "")
    try:
        return datetime.strptime(at, TIME).replace(tzinfo=UTC) if re.fullmatch(r"[0-9]{12}", at) else None
    except ValueError:
        return None


def around_of(request: Request, service: Service) -> int:
    """The kilometers around the city: those that the phone asks for, or those of the service."""
    asked = request.query_params.get("around", "")
    return int(asked if asked in map(str, DISTANCES) else service.fields["around"])


def zones_of(menu: Menu) -> list[tuple[int, tuple[int, int, int, int]]]:
    """The entries that have a zone, with their numbers in the list."""
    return [(number, entry.zone) for number, entry in enumerate(menu.entries, start=1) if entry.zone][:xml.MAX_RICH_ENTRIES]


def _line(words: dict, when: str, *what: str) -> str:
    """"Thu: 2/11°C, Rain"; an empty part is left out. "": they are all empty."""
    return f"{when}{words['colon']} {', '.join(filter(None, what))}" if any(what) else ""


def day_lines(forecast: Forecast, words: dict) -> list[str]:
    """For the models without pictures: now and today, then a line per day."""
    def extremes(day: Day) -> str:
        return f"{day.low}/{day.high}{forecast.unit}"

    today, *coming = forecast.days
    return [_line(words, words["now"], f"{forecast.temperature}{forecast.unit} ({extremes(today)})", words.get(forecast.kind, "")),
            *(_line(words, words["days"][day.date.weekday()], extremes(day), words.get(day.kind, "")) for day in coming)]


def _every_three_hours(forecast: Forecast, words: dict) -> Iterator[tuple[str, Hour, Sequence[Hour]]]:
    """("Thu 6h", this hour, the ones that end until the next line) of the hours of the graphs: the present one, then 0h, 3h, 6h..."""
    last = len(forecast.hours) - 1
    lines = [index for index, hour in enumerate(forecast.hours) if index < last and (not index or hour.time.hour % 3 == 0)]
    for index, following in pairwise([*lines, last]):
        hour = forecast.hours[index]
        yield f"{words['days'][hour.time.weekday()]} {hour.time.hour}h", hour, forecast.hours[index + 1:following + 1]


def hour_lines(forecast: Forecast, words: dict) -> list[str]:
    """The graph of the temperature, for the models without pictures; the rain is the one that falls until the next line."""
    lines = []
    for when, hour, until in _every_three_hours(forecast, words):
        fallen = round(sum(h.rain or 0 for h in until), 2 if forecast.fahrenheit else 1)
        # Open-Meteo gives the snow as rain: when it falls near zero or below, it may be either.
        cold = any(h.temperature is None or h.temperature <= (37 if forecast.fahrenheit else 3) for h in until if h.rain)
        rain = f"{words['water' if cold else 'rain']} {fallen:g} {forecast.rain_unit}".replace(".", words["decimal"]) if fallen else ""
        lines.append(_line(words, when, "" if hour.temperature is None else f"{round(hour.temperature)}{forecast.unit}", rain))
    return lines


def wind_lines(forecast: Forecast, words: dict) -> list[str]:
    """The graph of the wind, for the same models."""
    return [_line(words, when, "" if hour.wind is None else f"{round(hour.wind)} {forecast.wind_unit}",
                  "" if hour.gusts is None else f"{words['gusts']} {round(hour.gusts)}")
            for when, hour, _until in _every_three_hours(forecast, words)]


LINES: dict[str, Callable[[Forecast, dict], list[str]]] = {"days": day_lines, "hours": hour_lines, "wind": wind_lines}


def _url(state: State, path: str, name: str, **more: object) -> str:
    """An address for the phone with this name."""
    return f"{state.config.phone_base_url}/{path}?{urlencode({'name': name, **more})}"


def _refresh(address: str, seconds: int = AGAIN) -> dict[str, str]:
    """The phone asks for this address by itself, after so many seconds."""
    return {"Refresh": f"{seconds}; url={address}"}


def _xml(body: str, *, kept: bool = True, headers: dict[str, str] | None = None) -> Response:
    """`kept`: the phone keeps this page, and "Exit" comes back to it."""
    return Response(body, media_type="text/xml; charset=utf-8", headers={**({} if kept else EXPIRED), **(headers or {})})


def _message(words: dict, text: str, title: str = "", headers: dict[str, str] | None = None,
             keys: Sequence[SoftKey] = ()) -> Response:
    """A sentence of PSM's own, in the place of a page. `title`: of the menu or of the service, when the phone may know it.
    `headers`: of _refresh(), when the page may come later. `keys`: those of the page, when they lead to others; else "Exit"."""
    return _xml(xml.text(title or words[TITLES[text]], "", words[text], keys or [SoftKey(words["exit"], "SoftKey:Exit", FIRST)]),
                kept=False, headers=headers)


def _png(data: bytes) -> Response:
    return Response(data, media_type="image/png")
