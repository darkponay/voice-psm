"""The service: the administration pages, the pages of the phones, GET /health, and what Voice Apps shares: the login, CUCM's
address and account, CUCM's phones."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Mapping
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING, Any

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from voiceapps_client import Settings, VoiceApps
from voiceapps_client.phones import Phone, Phones
from voiceapps_client.systems import HOME_ASSISTANT, System

from voicepsm import rooms, weather
from voicepsm.ahead import Ahead
from voicepsm.areas import Areas
from voicepsm.automatic import Rooms
from voicepsm.config import Config
from voicepsm.cucm.services import PREFIX, Cucm
from voicepsm.homeassistant import HomeAssistant
from voicepsm.phone.texts import TEXTS, language
from voicepsm.phone.views import PhoneViews
from voicepsm.satellite import Satellite
from voicepsm.store import Catalog, Service, Store

if TYPE_CHECKING:
    from voicepsm.web.views import Views

APP = "voice-psm"  # the application's name for Voice Apps: its product file, its system user, its service
log = logging.getLogger(__name__)

# The settings of the page System > Settings, and what they are until somebody changes them.
DEFAULTS: dict[str, Any] = {"weather.on": True, "weather.units": "c", "weather.key": "", "satellite.on": True,
                            "phones.language": "en"}


class State:
    """What the pages and the service use."""

    def __init__(self, config: Config, store: Store, apps: VoiceApps, forecasts: weather.Weather | None = None,
                 satellite: Satellite | None = None, cucm: Cucm | None = None, house: HomeAssistant | None = None) -> None:
        self.config = config
        self.store = store
        self.apps = apps  # the common login, and CUCM's settings
        self.phones = Phones(apps, lists=("phones", "locales"))  # CUCM's phones, their addresses and their languages
        self.cucm = cucm or Cucm(config.phone_base_url)  # its phone services, and the phones subscribed to them
        self.weather = forecasts or weather.Weather()
        self.satellite = satellite or Satellite()
        self.house = house or HomeAssistant()
        self.areas = Areas(self)  # the rooms of the houses, as Home Assistant has them
        self.ahead = Ahead(self)
        self.settings = Settings()  # CUCM's address, the time zone... as Voice Apps last gave them; empty at the start
        self.options: dict[str, Any] = {}
        self.take_options()
        self._load("settings", self._load_settings)
        self._load("phones", self.phones.load)
        self._load("phone services", self.cucm.load)
        self._load("areas", self.areas.load)

    def _load(self, key: str, use: Any) -> None:
        """What was kept at the last run: PSM then works at once, also when Voice Apps does not answer."""
        text = self.store.kept(key)
        if text:
            try:
                use(text)
            except (KeyError, TypeError, ValueError, AttributeError):  # written by another version
                log.warning("the last copy of the %s cannot be used: they are asked for again", key)

    def _load_settings(self, text: str) -> None:
        self.settings = Settings.load(text)

    def take_options(self) -> None:
        """PSM's own settings, at the start and after each change."""
        self.options = {**DEFAULTS, **self.store.settings()}
        options = weather.Options(self.options["weather.on"], self.options["weather.units"] == "f", self.options["weather.key"])
        # What was asked ahead before a change may be old: until the next look at the services, the phones ask themselves.
        if options != self.weather.options:
            self.weather.options = options
            self.weather.follow([])
        if self.options["satellite.on"] != self.satellite.on:
            self.satellite.on = self.options["satellite.on"]
            self.satellite.follow([])

    async def take_settings(self, settings: Settings) -> None:
        """Voice Apps' settings: once at the start, then each time an administrator changes them."""
        self.settings = settings
        await asyncio.to_thread(self.store.keep, "settings", settings.dump())
        log.info("Voice Apps' settings: CUCM publisher %s", settings.publisher or "not set up yet")
        self.house.follow(self.houses)
        await self.cucm.take(settings)

    @property
    def houses(self) -> tuple[System, ...]:
        """The Home Assistant servers that are set in Voice Apps, by name."""
        return tuple(system for system in self.settings.systems if system.kind == HOME_ASSISTANT)

    def rooms(self, service: Service, words: Mapping[str, str] | None = None) -> Rooms:
        """The rooms of a house, with what Home Assistant puts in them: as the phones show them. `words`: of the language of a phone."""
        return Rooms(service, self.areas.readings, {system.id: system.name for system in self.houses},
                     (words or TEXTS[self.options["phones.language"]])["all_off"])

    def followed(self) -> set[str]:
        """The Home Assistant servers that fill the rooms of a service."""
        return {id for service in self.store.catalog().services.values() if service.template == rooms.TEMPLATE
                for id in rooms.followed(service)}

    async def keep_phones(self) -> None:
        await asyncio.to_thread(self.store.keep, "phones", self.phones.dump())

    async def keep_services(self) -> None:
        await asyncio.to_thread(self.store.keep, "phone services", self.cucm.dump())

    def opened_by(self, catalog: Catalog, phone: str) -> set[str]:
        """What a phone may open: what is chosen for it in PSM, with all that these menus lead to, and the services that it is
        subscribed to in CUCM."""
        return catalog.opened_by(phone) | {f"service:{id}" for id in self.cucm.reading.opened_by(phone) if id in catalog.services}

    def served(self, catalog: Catalog) -> set[str]:
        """The phones that may open something; their names in upper case."""
        reading = self.cucm.reading
        if any(reading.everywhere(id) for id in catalog.services):
            return {*catalog.allowed, *(name for name in list(self.phones.phones) if name.startswith(PREFIX))}  # list: from a thread
        return {*catalog.allowed, *(name for name in reading.phones if self.opened_by(catalog, name))}

    def language(self, phone: Phone | None) -> str:
        """The language of a phone's pages: CUCM's User Locale of the phone, else the one of the page Settings."""
        return language(phone.locale if phone else "", self.options["phones.language"])

    def health(self) -> dict[str, object]:
        """What voice-apps-install and an administrator read. Only what is known already: it must answer at once, also
        when Voice Apps or CUCM do not."""
        said = {None: "not asked yet", True: "answers", False: "does not answer"}[self.apps.answering]
        def state(on: bool, problem: str) -> str:
            return (problem or "no problem") if on else "off"

        return {"ready": self.apps.answering is True, "login (voice-apps)": said, "CUCM's phones": self.phones.health(),
                "CUCM's phone services": state(True, self.cucm.problem),
                "weather": state(self.options["weather.on"], self.weather.problem),
                "satellite": state(self.options["satellite.on"], self.satellite.problem),
                "Home Assistant": self.house.health(self.houses)}


def create_app(state: State, views: Views) -> Starlette:
    async def health(request: Request) -> JSONResponse:
        said = state.health()
        return JSONResponse(said, status_code=200 if said["ready"] else 503)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        """Beside the pages, as long as the service runs: Voice Apps' settings, CUCM's phones and its phone services are followed,
        the weather and the satellite are asked ahead, the rooms of Home Assistant are read again."""
        known = state.settings if state.settings.ready else None
        await state.cucm.take(state.settings)
        tasks = [asyncio.create_task(state.apps.watch(state.take_settings, known)),
                 asyncio.create_task(state.phones.watch(state.keep_phones)),
                 asyncio.create_task(state.cucm.watch(state.keep_services)),
                 asyncio.create_task(state.ahead.watch()), asyncio.create_task(state.areas.watch())]
        yield
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if state.phones.ready:
            try:
                await state.keep_phones()  # with the addresses: they count after a restart of the service
            except sqlite3.Error as err:
                log.warning("the copy of CUCM's phones could not be kept: %s", err)
        if state.cucm.reading.at:
            try:
                await state.keep_services()  # with the time of the last reading: until now, only what was new was kept
            except sqlite3.Error as err:
                log.warning("the copy of CUCM's phone services could not be kept: %s", err)
        try:
            await state.areas.keep_times()
        except sqlite3.Error as err:
            log.warning("the copy of the rooms of Home Assistant could not be kept: %s", err)
        await state.cucm.aclose()
        await state.weather.aclose()
        await state.satellite.aclose()
        await state.apps.aclose()

    # http_error: Starlette's own answers (404, 405...) carry the pages' security headers too.
    app = Starlette(routes=[*views.routes(), *PhoneViews(state).routes(), Route("/health", health)], lifespan=lifespan,
                    exception_handlers={HTTPException: views.http_error, Exception: views.server_error})
    app.router.redirect_slashes = False  # such a redirect would name the backend, http://voice-psm/, to the browser
    return app
