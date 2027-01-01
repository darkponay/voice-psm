"""What the pages of the phones are answered with: a request that was accepted, the addresses, and the XML objects that say no."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from starlette.responses import Response
from voiceapps_client.phones import Phone
from voiceapps_client.texts import when

from voicepsm import models
from voicepsm.models import Model
from voicepsm.phone import xml
from voicepsm.phone.texts import TEXTS
from voicepsm.phone.xml import SoftKey
from voicepsm.store import Catalog
from voicepsm.templates import VIEWS

if TYPE_CHECKING:
    from voicepsm.server import State

EXPIRED = {"Expires": "Sat, 01 Jan 2000 00:00:00 GMT"}  # the 8800 want a date after 1970
# The places of the softkeys. On the menus of a 7900, the phone's own "Select" and "Exit" have them. The 8900 and 9900 put their
# own "Exit" first; the guide does not say whether they follow the places that a page asks for.
FIRST, SECOND, LAST = 1, 2, 3
AGAIN = VIEWS[0].refresh  # seconds after which a page that says "not now" is asked for again

TITLES = {"denied": "denied_title", "gone": "gone_title", "starting": "wait_title", "no_address": "wait_title"}


class Asked:
    """A request that was accepted: who asks, and how to answer."""

    def __init__(self, state: State, phone: Phone, catalog: Catalog) -> None:
        self.state, self.phone, self.catalog = state, phone, catalog
        self.model: Model = models.of(phone.model)
        self.latin = models.latin_only(phone.model, phone.locale)
        self.words = TEXTS[state.language(phone)]
        self.number = 0  # among the requests to the houses, in their order: phone/house.py sets it

    def url(self, path: str, **more: object) -> str:
        return url_of(self.state, path, self.phone.name, **more)

    def of(self, ref: str) -> str:
        """The address of a menu or of a service."""
        return self.url(ref.replace(":", "/"))

    def said(self, text: str) -> str:
        """A text that somebody typed, as this model can show it."""
        return xml.latin(text) if self.latin else text

    def hour(self, at: datetime) -> str:
        """In Voice Apps' time zone."""
        return when(at.isoformat(), self.zone).split()[1]

    @property
    def zone(self) -> ZoneInfo | None:
        """Voice Apps' time zone; None: the server's."""
        try:
            return ZoneInfo(self.state.settings.timezone) if self.state.settings.timezone else None
        except (KeyError, ValueError):
            return None


def url_of(state: State, path: str, name: str, **more: object) -> str:
    """An address for the phone with this name."""
    return f"{state.config.phone_base_url}/{path}?{urlencode({'name': name, **more})}"


def refresh(address: str, seconds: int = AGAIN) -> dict[str, str]:
    """The phone asks for this address by itself, after so many seconds."""
    return {"Refresh": f"{seconds}; url={address}"}


def answer(body: str, *, kept: bool = True, headers: dict[str, str] | None = None) -> Response:
    """`kept`: the phone keeps this page, and "Exit" comes back to it."""
    return Response(body, media_type="text/xml; charset=utf-8", headers={**({} if kept else EXPIRED), **(headers or {})})


def message(words: dict, text: str, title: str = "", headers: dict[str, str] | None = None,
             keys: Sequence[SoftKey] = ()) -> Response:
    """A sentence of PSM's own, in the place of a page. `title`: of the menu or of the service, when the phone may know it.
    `headers`: of refresh(), when the page may come later. `keys`: those of the page, when they lead to others; else "Exit"."""
    return answer(xml.text(title or words[TITLES[text]], "", words[text], keys or [SoftKey(words["exit"], "SoftKey:Exit", FIRST)]),
                kept=False, headers=headers)


def png(data: bytes) -> Response:
    return Response(data, media_type="image/png")
