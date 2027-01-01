"""The rooms that Home Assistant fills, on the page of a house: the group "Home Assistant Settings", and the page that opens when a
server is ticked there.

    GET  /ui/services/<id>/automatic?server=<id>     the rooms that this server has now, to choose those of the phones. With several
                                                     server=, one page after the other
    POST /ui/services/<id>/automatic                 its button Save: from then on, this server fills the rooms of the service
    POST /ui/services/<id>/automatic/refresh         Refresh: the servers of the service are read now

Before Save, nothing is kept: a server that was ticked, and whose page was left, is not ticked when the page of the service opens again.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Sequence
from dataclasses import replace
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from voiceapps_client import Session, forms, texts
from voiceapps_client.forms import Fact, Field, Group, Row
from voiceapps_client.pages import SAVE, Button
from voiceapps_client.systems import System, SystemProblem

from voicepsm import icons
from voicepsm.areas import Reading
from voicepsm.automatic import Rooms, fill
from voicepsm.rooms import Room
from voicepsm.web.common import SERVICE, WHOLE, IconCell, Table, Tick, path_of
from voicepsm.web.rooms import TOPIC, ticked

log = logging.getLogger(__name__)

TITLE = "Automatic Rooms"
AUTOMATIC = Field("automatic", TITLE, "checks",
                  help="The servers whose rooms come by themselves, filled. What changes in Home Assistant then changes here, within a minute. "
                       "Tick a server, then Save: a page shows its rooms, to choose those of the phones. When you untick it, its rooms stay as "
                       "they are, and no longer change with it.")
IN_HELP = replace(AUTOMATIC, kind="text")  # without "Allowed values": they are the servers of Voice Apps

BEFORE_SAVE = "Nothing is on the phones before Save. A room that is made later in Home Assistant comes by itself, at the end."
BY_HAND = "Filled by hand. Tick it to fill it from Home Assistant too."
ONCE = "Filled from Home Assistant before. It keeps its lines, and receives the others."
REMOVED = "Not in this service now. Tick it to put it back, with what you changed in it."
NOT_ON = "Automatic Rooms could not be turned on."
ROOMS_CHANGED = ("Update failed. Home Assistant changed its rooms while this page was open. What you typed is still here: look at the rooms "
                 "again, then click Save.")


class AutomaticPages:
    """(a part of Views)"""

    def automatic_routes(self) -> list[Route]:
        at = f"/ui{SERVICE.path}/{{id:number}}/automatic"
        return [Route(at, self.ask_automatic), Route(at, self.save_automatic, methods=["POST"]),
                Route(f"{at}/refresh", self.refresh_rooms, methods=["POST"])]

    # ----- on the page of the service ---------------------------------------------------------------------------------

    def _automatic_field(self) -> Field:
        return replace(AUTOMATIC, choices=tuple((system.id, system.name) for system in self.state.houses))

    def _automatic_group(self, house: Rooms, typed: forms.Typed | None) -> Group:
        field, service = self._automatic_field(), house.service
        rows: list[Any] = [Row(field, typed.texts.get(field.key, ()) if typed else house.automatic, typed.errors.get(field.key, "") if typed else "")]
        followed = self._followed(house)
        if service.id and followed:
            refresh = Button("Refresh", "refresh", post=f"{path_of(service.ref)}/automatic/refresh")
            readings = [house.readings.get(system.id) for system in followed]
            rows.append(Fact("Read from Home Assistant", self.when(min(reading.at for reading in readings)) if all(readings) else "not yet",
                             button=refresh))
            rows += [Fact("Last Answer", problem, "error") for system in followed if (problem := self.state.areas.problems.get(system.id))]
        return Group("Home Assistant Settings", rows)

    def _followed(self, house: Rooms) -> list[System]:
        return [system for system in self.state.houses if system.id in house.automatic]

    # ----- the page of a server ---------------------------------------------------------------------------------------

    def _not_followed(self, house: Rooms, ids: Iterable[str]) -> list[System]:
        """Of these servers, those that do not fill the rooms of the service yet."""
        found = {system.id: system for system in self.state.houses if system.id not in house.automatic}
        return [found[id] for id in dict.fromkeys(ids) if id in found]

    @staticmethod
    def _automatic_path(house: Rooms, servers: Sequence[str]) -> str:
        """The page of the first of these servers; the page of the service when there is none."""
        path = path_of(house.service.ref)
        return f"{path}/automatic?{'&'.join(f'server={id}' for id in servers)}" if servers else path

    async def ask_automatic(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        house = self._house_service(request)
        servers = self._not_followed(house, request.query_params.getlist("server")) if house else []
        if servers:
            try:
                await self.state.areas.read(servers[0], asked=True)
            except SystemProblem as problem:
                session.flash.append(("error", f"{NOT_ON} {problem}"))
                return self._redirect(self._automatic_path(house, [system.id for system in servers[1:]]))
            house = self._house_service(request)  # it may have changed while Home Assistant was read
            servers = self._not_followed(house, [system.id for system in servers]) if house else []
        if house is None:
            return self._no_record(session, SERVICE, request.path_params["id"])
        if not servers or servers[0].id not in house.readings:
            return self._redirect(path_of(house.service.ref))
        return self._automatic_page(session, house, servers)

    @staticmethod
    def _listed(house: Rooms, reading: Reading) -> str:
        """What the page shows: a digest of the service, and one of the rooms of Home Assistant."""
        return f"{forms.digest(house.service)}.{forms.digest([(area.id, area.name) for area in reading.areas])}"

    def _automatic_page(self, session: Session, house: Rooms, servers: Sequence[System], status: int = 200, *, show: set[str] | None = None,
                        messages: Iterable[tuple[str, str]] = ()) -> Response:
        """`show`: what was ticked, of a form that is shown again."""
        system, service = servers[0], house.service
        reading, cells = house.readings[system.id], []
        removed = {room.area for room in house.saved if room.server == system.id and room.hidden}
        for area in reading.areas:
            one = fill(Room(server=system.id, area=area.id, name="", icon=""), reading, area, {}, house.all_off)
            hand = house.namesake(system.id, area)
            linked = bool(hand and hand.room.area)
            here = (ONCE if linked else BY_HAND) if hand else REMOVED if area.id in removed else ""
            on = area.id in show if show is not None else not here or linked
            cells.append([Tick("show", area.id, f"Show {area.name}", on), IconCell(area.name, picture=icons.key_of(one.room.icon)),
                          len(one.room.scenes), len(one.room.devices), one.to_check or "", here])
        table = Table(f"Rooms of {system.name}", columns=("Show", "Name", "Scenes", "Devices", "To Check", "Now in This Service"), cells=cells,
                      empty="No room in this Home Assistant.", text=[BEFORE_SAVE])
        return self.page("record.html", session, status, title=TITLE, topic=TOPIC, related=self._back_to(service), groups=[table], buttons=[SAVE],
                         save=f"{path_of(service.ref)}/automatic", digest=self._listed(house, reading), messages=list(messages),
                         hidden={"server": [one.id for one in servers]})

    async def save_automatic(self, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}"
        session, form, refused = await self._posted(request, back=back)
        if refused is not None:
            return refused
        house = self._house_service(request)  # from here to the write, nothing else runs
        if house is None:
            return self._no_record(session, SERVICE, request.path_params["id"])
        asked = [str(id) for id in form.getlist("server")]
        servers = self._not_followed(house, asked)
        if not servers:  # somebody else did it meanwhile, or the server was deleted
            session.flash.append(("error", texts.changed_meanwhile("This service", house.service.set_by) if set(asked) & set(house.automatic)
                                  else f"{NOT_ON} This server was deleted in Voice Apps."))
            return self._redirect(back)
        system = servers[0]
        reading = house.readings.get(system.id)
        if reading is None:  # PSM was started again meanwhile
            return self._redirect(self._automatic_path(house, [one.id for one in servers]))
        if WHOLE not in form:
            return self._refuse(400, "The form is not complete.")
        show, listed = ticked(form, "show"), self._listed(house, reading)
        if form.get("digest") != listed:
            by_hand = str(form.get("digest")).partition(".")[0] != listed.partition(".")[0]
            return self._automatic_page(session, house, servers, 409, show=show if system.id == asked[0] else None, messages=[
                ("error", texts.changed_meanwhile("This service", house.service.set_by) if by_hand else ROOMS_CHANGED)])
        self._write_rooms(session, house.follow(system.id, show), f"lets Home Assistant “{system.name}” fill the rooms of")
        session.flash.append(("info", texts.UPDATED))
        await self.state.areas.save()
        return self._redirect(self._automatic_path(house, [one.id for one in servers[1:]]))

    async def refresh_rooms(self, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}"
        session, _form, refused = await self._posted(request, back=back)
        if refused is not None:
            return refused
        house = self._house_service(request)
        if house is None:
            return self._no_record(session, SERVICE, request.path_params["id"])
        # What fails is on the page of the service: "Last Answer".
        found = await asyncio.gather(*(self.state.areas.read(system, asked=True) for system in self._followed(house)), return_exceptions=True)
        for problem in found:
            if isinstance(problem, BaseException) and not isinstance(problem, SystemProblem):
                raise problem
        await self.state.areas.save()
        return self._redirect(back)
