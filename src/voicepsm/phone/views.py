"""The pages of the phones. Apache maps http://<host>/psm/phone/... (port 80) to /phone/... here.

    GET /phone/menu/<id>?name=SEP...            a menu, in the richest form that the phone's model accepts
    GET /phone/menu/<id>?name=SEP...&list=1     the same menu as a list, whatever its kind
    GET /phone/service/<id>?name=SEP...         a service
    GET /phone/picture/menu/<id>?name=SEP...    the picture of a menu, for the phone's model
    GET /phone/picture/service/<id>?name=SEP... the picture of a service: the weather, drawn; or a picture that was uploaded
    GET /phone/icon/<key>                       an icon of the menus

A phone has no password. Three checks take its place, for the pictures too:
- the request says which phone it is from (name=): a phone writes its own name there;
- it comes from the address that CUCM shows for this phone (voiceapps_client.phones);
- the menu or the service was chosen for this phone in PSM, or a menu that was chosen for it leads there.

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
from typing import TYPE_CHECKING
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route
from voiceapps_client.phones import Phone, Verdict, parse_ip
from voiceapps_client.texts import when

from voicepsm import models, pictures
from voicepsm.models import Model, Size
from voicepsm.phone import xml
from voicepsm.phone.texts import TEXTS
from voicepsm.phone.xml import Item, SoftKey
from voicepsm.store import Catalog, Menu, Service
from voicepsm.templates import TEMPLATES
from voicepsm.weather import Day, Forecast, Place

if TYPE_CHECKING:
    from voicepsm.server import State

log = logging.getLogger(__name__)

RECORDS = ("menu", "service")
NAME = re.compile(r"[A-Za-z0-9._-]{1,50}")
PREFIX = "SEP"  # of the phones: a softphone, an analog gateway show no page
EXPIRED = {"Expires": "Sat, 01 Jan 2000 00:00:00 GMT"}  # the 8800 want a date after 1970
# The places of the softkeys. On the menus of a 7900, the phone's own "Select" and "Exit" have them. The 8900 and 9900 put their
# own "Exit" first; the guide does not say whether they follow the places that a page asks for.
FIRST, LAST = 1, 3

# What a phone says of itself: written in the log once per phone, to compare it with Cisco's guides.
PHONE_HEADERS = ("x-ciscoipphonemodelname", "x-ciscoipphonedisplay", "x-ciscoipphonesdkversion", "accept-charset", "user-agent")
MOST_SEEN = 10_000
MOST_MADE = 200  # pictures kept in memory as the phones receive them, 50 KB or so each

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
        if verdict is Verdict.NO_DATA:
            log.warning("%s asked for %s: Voice Apps has not said yet where the phones are", name, ref)
            as_list = {"list": 1} if "list" in request.query_params else {}
            return _message(words, "no_address" if phones.ready else "starting",
                            again=_url(self.state, ref.replace(":", "/"), name, **as_list))
        if not verdict.allowed or phone is None:
            log.warning("refused %s to %s, from %s: %s", ref, name, forwarded, verdict.value)
            return _message(words, "denied")
        self._log_headers(phone, request)
        catalog = await asyncio.to_thread(self.state.store.catalog)
        asked = Asked(self.state, phone, catalog)
        if ref not in catalog.opened_by(name):
            if catalog.get(ref) is None:
                log.info("%s asked for %s, which no longer exists", name, ref)
                return _message(asked.words, "gone")
            log.warning("refused %s to %s: it was not chosen for this phone", ref, name)
            return _message(asked.words, "denied")
        return asked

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
        return await self._service(asked, record)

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

    async def _service(self, asked: Asked, service: Service) -> Response:
        words, title = asked.words, asked.said(service.name)
        if service.template == "weather":
            return await self._weather(asked, service, title)
        text = asked.said(str(service.fields.get("text", "")))
        if service.template == "picture" and asked.model.pictures and service.picture:
            _page, wide = page_of(asked.model, bool(service.fields.get("wide")))
            url = asked.url(f"picture/service/{service.id}", v=service.picture)
            return _xml(xml.picture(title, "", url, [SoftKey(words["exit"], "SoftKey:Exit", FIRST)], wide), kept=False)
        return _xml(xml.text(title, "", text or words["no_picture"], [SoftKey(words["exit"], "SoftKey:Exit", FIRST)]), kept=False)

    async def _weather(self, asked: Asked, service: Service, title: str) -> Response:
        words = asked.words
        forecast = await self.state.weather.forecast(Place.load(service.fields["place"]))
        if forecast is None:
            return _message(words, "no_weather", title, again=asked.of(service.ref))
        # The time of the forecast, and who made it: the licence of Open-Meteo asks for its name.
        asked_at = when(forecast.asked_at.isoformat(), self._zone()).split()[1]
        prompt = f"Open-Meteo.com, {asked_at}"
        keys = [SoftKey(words["update"], "SoftKey:Update", FIRST), SoftKey(words["exit"], "SoftKey:Exit", LAST)]
        if asked.model.pictures:
            url = asked.url(f"picture/service/{service.id}", v=round(forecast.asked_at.timestamp()))
            body = xml.picture(title, prompt, url, keys)
        else:
            lines = weather_lines(forecast, words)
            if asked.model.one_line:  # else the name of the service is not shown
                lines, prompt = [*lines, prompt], ""
            body = xml.text(title, prompt, "\n".join(lines), keys)
        return _xml(body, kept=False, headers=_refresh(asked.of(service.ref)))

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
            forecast = await self.state.weather.forecast(Place.load(record.fields["place"]))
            if forecast is None or asked.model.size is None:
                return PlainTextResponse("no picture", 404)
            words = pictures.WeatherWords(asked.words.get(forecast.kind, ""), tuple(
                asked.words["days"][day.date.weekday()] for day in forecast.days))
            data = await asyncio.to_thread(pictures.weather, forecast, words, asked.model, asked.model.size)
            return _png(data)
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

    async def icon(self, request: Request) -> Response:
        """The same for every phone, and nothing of anybody: no check."""
        key = request.path_params["key"]
        if key != pictures.BLANK_ICON and key not in pictures.ICONS:
            return PlainTextResponse("no such icon", 404)
        return _png(pictures.blank_icon() if key == pictures.BLANK_ICON else pictures.icon(key))


# ----- answers --------------------------------------------------------------------------------------------------------


def zones_of(menu: Menu) -> list[tuple[int, tuple[int, int, int, int]]]:
    """The entries that have a zone, with their numbers in the list."""
    return [(number, entry.zone) for number, entry in enumerate(menu.entries, start=1) if entry.zone][:xml.MAX_RICH_ENTRIES]


def page_of(model: Model, wide: bool) -> tuple[Size, bool]:
    """(the size of a picture's page on this model, is it the wide one?)"""
    return (model.wide, True) if wide and model.wide else (model.size, False)


def weather_lines(forecast: Forecast, words: dict) -> list[str]:
    """For the models without pictures: now and today, then a line per day."""
    def line(when: str, degrees: str, kind: str) -> str:
        return ", ".join(filter(None, (f"{when}{words['colon']} {degrees}", words.get(kind, ""))))

    def extremes(day: Day) -> str:
        return f"{day.low}/{day.high}{forecast.unit}"

    today, *coming = forecast.days
    return [line(words["now"], f"{forecast.temperature}{forecast.unit} ({extremes(today)})", forecast.kind),
            *(line(words["days"][day.date.weekday()], extremes(day), day.kind) for day in coming)]


def _url(state: State, path: str, name: str, **more: object) -> str:
    """An address for the phone with this name."""
    return f"{state.config.phone_base_url}/{path}?{urlencode({'name': name, **more})}"


def _refresh(address: str) -> dict[str, str]:
    """The phone asks for this address by itself, as often as for the weather."""
    return {"Refresh": f"{TEMPLATES['weather'].refresh}; url={address}"}


def _xml(body: str, *, kept: bool = True, headers: dict[str, str] | None = None) -> Response:
    """`kept`: the phone keeps this page, and "Exit" comes back to it."""
    return Response(body, media_type="text/xml; charset=utf-8", headers={**({} if kept else EXPIRED), **(headers or {})})


def _message(words: dict, text: str, title: str = "", again: str = "") -> Response:
    """A sentence of PSM's own, in the place of a page. `title`: of the menu or of the service, when the phone may know it.
    `again`: the address of the page, when it may come later."""
    keys = [SoftKey(words["exit"], "SoftKey:Exit", FIRST)]
    return _xml(xml.text(title or words[TITLES[text]], "", words[text], keys), kept=False, headers=_refresh(again) if again else None)


def _png(data: bytes) -> Response:
    return Response(data, media_type="image/png")
