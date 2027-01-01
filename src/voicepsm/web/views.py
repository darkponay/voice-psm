"""The administrators' pages. Apache maps the public address, https://<host>/psm/..., to /ui/... here.

    GET /ui/about            the page after the login
    System > Settings        web/settings.py
    Services > Menus         web/menus.py
    Services > Services      web/services.py, and web/cucm.py for the service in CUCM, web/rooms.py for the rooms of a house,
                             web/automatic.py for those that Home Assistant fills
    Device > Phones          web/phones.py
    Device > Phone Models    web/phones.py

Two classes of Voice Apps' library do what is the same in every application. CommonPages: the login, Logout, the inactivity
box, the security headers. PageKit: how a page looks and works, as CUCM's. The files of this folder give the data: no HTML,
except the page of a menu or of a service (templates/record.html) and the online help (templates/help/).

The database is read and written here without a thread: it is small, and nothing comes between a check and the write that
depends on it. Only the pictures are worked on in a thread.
"""

from __future__ import annotations

import importlib.metadata
import logging
import platform
import socket
from typing import TYPE_CHECKING, Any

import jinja2
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from voiceapps_client import Session
from voiceapps_client.onlinehelp import Help, Section, Topic
from voiceapps_client.pages import Entry, Menu, PageKit
from voiceapps_client.web import CommonPages

from voicepsm.phone.xml import MAX_ENTRIES, MAX_RICH_ENTRIES
from voicepsm.rooms import MOST_ROOMS
from voicepsm.server import APP
from voicepsm.templates import TEMPLATES
from voicepsm.web import automatic, menus, phones, rooms, services, settings
from voicepsm.web.automatic import AutomaticPages
from voicepsm.web.common import MENU, PICTURE, SERVICE, Shared
from voicepsm.web.cucm import CucmPages
from voicepsm.web.menus import MenuPages
from voicepsm.web.phones import PhonePages
from voicepsm.web.rooms import RoomPages
from voicepsm.web.services import ServicePages
from voicepsm.web.settings import SettingsPages

if TYPE_CHECKING:
    from voicepsm.server import State

NAME = "Phone Services Manager"  # the title of the header: the name of the product file
NOTICE = "PSM makes the menus and the services of the phones, for every model."  # the product file's too
SHEET = b".phone-icon { vertical-align: middle; }\n"  # the icons of the phones beside a word: no other application has them
HTTPS_HEADER = "x-voice-psm-https"  # set by deploy/apache/voice-psm-ssl.conf, and only there
log = logging.getLogger(__name__)


def version() -> str:
    """The version that is installed: the one of pyproject.toml."""
    try:
        return importlib.metadata.version(APP)
    except importlib.metadata.PackageNotFoundError:
        return "not installed (a folder of the code)"


def system() -> str:
    """The operating system: "Debian GNU/Linux 13 (trixie)"."""
    try:
        return platform.freedesktop_os_release()["PRETTY_NAME"]
    except (OSError, KeyError):
        return f"{platform.system()} {platform.release()}"


class Views(MenuPages, ServicePages, RoomPages, AutomaticPages, CucmPages, PhonePages, SettingsPages, Shared, PageKit, CommonPages):
    help = Help("PSM Administration Online Help", (  # each topic is a template: templates/help/<id>.html
        Section("PSM Administration Overview", (Topic("overview", "PSM Administration Overview"),)),
        Section("System Menu", (Topic("settings", "Settings"),)),
        Section("Services Menu", (Topic("menus", "Menus"), Topic("services", "Services"), Topic("rooms", "Rooms of a House"))),
        Section("Device Menu", (Topic("phones", "Phones"), Topic("models", "Phone Models"))),
        Section("Troubleshooting", (Topic("troubleshooting", "Troubleshooting"),)),
    ))

    def __init__(self, state: State) -> None:
        self.state = state
        self.set_up_common(state.apps, state.config.admin_base_url, name=NAME)
        self.set_up_pages(jinja2.PackageLoader("voicepsm.web"), sheet=("/psm.css", SHEET))

    def routes(self) -> list[Route]:
        # shared_routes() first: "/menus/delete" is not a menu.
        return [*self.common_routes(), *self.page_routes(), Route("/ui/about", self.about), *self.shared_routes(),
                *self.menu_routes(), *self.service_routes(), *self.room_routes(), *self.automatic_routes(), *self.cucm_routes(),
                *self.phone_routes(), *self.settings_routes()]

    def menus(self, session: Session) -> list[Menu]:
        """The menus. PageKit adds Help at the end."""
        return [Menu("System", [Entry("Settings", settings.PATH)]),
                Menu("Services", [Entry("Menus", MENU.path), Entry("Services", SERVICE.path)]),
                Menu("Device", [Entry("Phones", phones.PATH), Entry("Phone Models", "/models")])]

    def targets(self) -> dict[str, str]:
        """What Related Links may open."""
        return {"menus": MENU.path, "services": SERVICE.path, "phones": phones.PATH}

    def help_context(self, topic: str) -> dict[str, Any]:
        """What the topics use: the fields, which hold their own descriptions, and the limits."""
        return {"settings": settings.GROUPS, "menu": menus.FIELDS, "service": services.FIELDS, "picture": PICTURE,
                "templates": [(t, services.used(t)) for t in TEMPLATES.values()], "most": MAX_ENTRIES,
                "most_rich": MAX_RICH_ENTRIES, "room": rooms.IN_HELP, "automatic": [automatic.IN_HELP], "line": rooms.LINE_FIELDS, "parts": rooms.PARTS,
                "most_rooms": MOST_ROOMS}

    def _https(self, request: Request) -> bool:
        """CommonPages asks: did the request come over HTTPS? Apache's header says so, and only Apache reaches the socket."""
        return request.headers.get(HTTPS_HEADER) == "1"

    async def about(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        catalog = self.state.store.catalog()
        n = len(self._desk_phones())
        facts = [
            f"System version: {version()}",
            f"Installation: {system()}, Python {platform.python_version()}, server {socket.gethostname()}",
            f"Menus: {len(catalog.menus) or 'none yet'}",
            f"Services: {len(catalog.services) or 'none yet'}",
            f"Phones: {n} in CUCM, {len(self.state.served(catalog))} with a menu or a service" if self.state.phones.ready
            else "Phones: CUCM's list was not read yet",
        ]
        return self.page("voiceapps/about.html", session, topic="overview", about=[
            NOTICE, "Weather data by Open-Meteo.com. The places are GeoNames'.",
            "The satellite pictures contain modified EUMETSAT Meteosat GeoColour data and NASA Black Marble."], short_name="PSM", facts=facts)
