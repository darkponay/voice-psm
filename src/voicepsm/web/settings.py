"""System > Settings.

    GET  /ui/settings
    POST /ui/settings/save

The database keeps only the values that are not the default. Open-Meteo's key is never shown again.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from voiceapps_client import Session, forms, texts
from voiceapps_client.forms import Fact, Field, Group, Row
from voiceapps_client.pages import SAVE

from voicepsm.phone.texts import LANGUAGES
from voicepsm.server import DEFAULTS

log = logging.getLogger(__name__)

PATH = "/settings"
KEY = Field("weather.key", "API Key", "password", size=40, longest=128, confirm=False,
            help="Only for a use that Open-Meteo's free offer does not cover, as in a company: the key that Open-Meteo gives to its "
                 "customers. At home, leave it empty.")
FORGET = Field("weather.forget", "Delete the API Key", "bool")
GROUPS = (
    ("Weather Settings", (
        Field("weather.on", "Open-Meteo", "switch", default=DEFAULTS["weather.on"],
              help="PSM asks open-meteo.com for the weather of the cities. It sends the name of a city when you save it or "
                   "ask for its other places, then its position: nothing about the phones or the people. Disabled: nothing is sent, the "
                   "phones say that the weather is not available, and no other city can be looked up, for the satellite either."),
        Field("weather.units", "Units", "choice", (("c", "Celsius"), ("f", "Fahrenheit")), default=DEFAULTS["weather.units"],
              help="Of the weather on the phones. With Celsius: millimeters and km/h. With Fahrenheit: inches and miles per hour."),
        KEY,
    )),
    ("Satellite Settings", (
        Field("satellite.on", "EUMETSAT", "switch", default=DEFAULTS["satellite.on"],
              help="PSM asks view.eumetsat.int for the pictures of the satellite, for the services that a phone may open. It sends the "
                   "limits of a map around the city: nothing about the phones or the people. Disabled: nothing is sent, and the phones say that the "
                   "picture is not available."),
    )),
    ("Phone Page Settings", (
        Field("phones.language", "Language of an Unknown Locale", "choice", tuple(LANGUAGES.items()),
              default=DEFAULTS["phones.language"],
              help="PSM's own texts (the days, the weather, a refusal) are in the language of the phone: its User Locale in CUCM. A "
                   "phone whose locale is not English, French, German or Spanish shows them in this one."),
    )),
)
FIELDS = tuple(field for _legend, fields in GROUPS for field in fields)


class SettingsPages:
    """(a part of Views)"""

    def settings_routes(self) -> list[Route]:
        return [Route(f"/ui{PATH}", self.settings), Route(f"/ui{PATH}/save", self.save_settings, methods=["POST"])]

    def _digest(self) -> str:
        return forms.digest(self.state.store.settings())

    def _settings_page(self, session: Session, status: int = 200, *, typed: forms.Typed | None = None,
                       messages: Iterable[tuple[str, str]] = ()) -> Response:
        options = self.state.options
        shown = {f.key: forms.as_text(f, options[f.key]) for f in FIELDS} | (typed.texts if typed else {})
        errors = typed.errors if typed else {}
        rows: dict[str, list[Any]] = {legend: [
            Row(f, shown[f.key], errors.get(f.key, ""), "set" if f is KEY and options[KEY.key] else "") for f in fields]
            for legend, fields in GROUPS}
        if options[KEY.key]:
            rows["Weather Settings"].append(Row(FORGET, "0"))
        for on, problem, legend in ((options["weather.on"], self.state.weather.problem, "Weather Settings"),
                                    (options["satellite.on"], self.state.satellite.problem, "Satellite Settings")):
            if on and problem:
                rows[legend].append(Fact("Last Answer", f"{problem}.", "warning"))
        if errors:
            messages = [("error", forms.refused(errors, FIELDS)), *messages]
        return self.page("voiceapps/form.html", session, status, title="Settings", topic="settings", buttons=[SAVE],
                         save=f"{PATH}/save", digest=self._digest(), groups=[Group(*group) for group in rows.items()], messages=messages)

    async def settings(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        return refused if refused is not None else self._settings_page(session)

    async def save_settings(self, request: Request) -> Response:
        session, form, refused = await self._posted(request, back=PATH)
        if refused is not None:
            return refused
        if form.get("digest") != self._digest():
            return self._settings_page(session, 409, messages=[("error", texts.changed_meanwhile("This page"))])
        typed = forms.read(FIELDS, form, kept=[KEY.key], check=_rule)
        if typed.absent:
            return self._refuse(400, "The form is not complete.")
        if typed.errors:
            return self._settings_page(session, 400, typed=typed)
        values = dict(typed.values)
        if form.get(FORGET.name) and str(form.getlist(FORGET.name)[-1]) == "1":
            values[KEY.key] = ""
        elif not values[KEY.key]:
            del values[KEY.key]  # nothing was typed: the one that is saved stays
        store = self.state.store
        wanted = forms.to_write(values, store.settings(), DEFAULTS)
        if wanted:
            store.set_settings(wanted)
            self.state.take_options()
            log.info("%s changed the settings: %s", session.userid, ", ".join(sorted(wanted)))
        session.flash.append(("info", texts.UPDATED if wanted else texts.NO_CHANGE))
        return self._redirect(PATH)


def _rule(field: Field, value: Any) -> str | None:
    if field is KEY and not (value.isascii() and value.isprintable() and " " not in value):
        return "A key has letters and digits, without spaces."
    return None
