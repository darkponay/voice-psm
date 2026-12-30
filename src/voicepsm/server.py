"""The service: the administration pages, the pages of the phones, GET /health, and what Voice Apps shares: the login, CUCM's
address, CUCM's phones."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING, Any

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from voiceapps_client import Settings, VoiceApps
from voiceapps_client.phones import Phone, Phones

from voicepsm import weather
from voicepsm.ahead import Ahead
from voicepsm.config import Config
from voicepsm.phone.texts import language
from voicepsm.phone.views import PhoneViews
from voicepsm.satellite import Satellite
from voicepsm.store import Store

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
                 satellite: Satellite | None = None) -> None:
        self.config = config
        self.store = store
        self.apps = apps  # the common login, and CUCM's settings
        self.phones = Phones(apps, lists=("phones", "locales"))  # CUCM's phones, their addresses and their languages
        self.weather = forecasts or weather.Weather()
        self.satellite = satellite or Satellite()
        self.ahead = Ahead(self)
        self.settings = Settings()  # CUCM's address, the time zone... as Voice Apps last gave them; empty at the start
        self.options: dict[str, Any] = {}
        self.take_options()
        self._load("settings", self._load_settings)
        self._load("phones", self.phones.load)

    def _load(self, key: str, use: Any) -> None:
        """What was kept at the last run: PSM then works at once, also when Voice Apps does not answer."""
        text = self.store.kept(key)
        if text:
            try:
                use(text)
            except (KeyError, TypeError, ValueError, AttributeError):  # written by another version
                log.warning("the last copy of Voice Apps' %s cannot be used: it is asked for again", key)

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

    async def keep_phones(self) -> None:
        await asyncio.to_thread(self.store.keep, "phones", self.phones.dump())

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
                "weather": state(self.options["weather.on"], self.weather.problem),
                "satellite": state(self.options["satellite.on"], self.satellite.problem)}


def create_app(state: State, views: Views) -> Starlette:
    async def health(request: Request) -> JSONResponse:
        said = state.health()
        return JSONResponse(said, status_code=200 if said["ready"] else 503)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        """Beside the pages, as long as the service runs: Voice Apps' settings and CUCM's phones are followed, the weather and the
        satellite are asked ahead."""
        known = state.settings if state.settings.ready else None
        tasks = [asyncio.create_task(state.apps.watch(state.take_settings, known)),
                 asyncio.create_task(state.phones.watch(state.keep_phones)),
                 asyncio.create_task(state.ahead.watch())]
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
        await state.weather.aclose()
        await state.satellite.aclose()
        await state.apps.aclose()

    # http_error: Starlette's own answers (404, 405...) carry the pages' security headers too.
    app = Starlette(routes=[*views.routes(), *PhoneViews(state).routes(), Route("/health", health)], lifespan=lifespan,
                    exception_handlers={HTTPException: views.http_error, Exception: views.server_error})
    app.router.redirect_slashes = False  # such a redirect would name the backend, http://voice-psm/, to the browser
    return app
