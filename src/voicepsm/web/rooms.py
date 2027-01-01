"""The rooms of a service of Home Assistant: the group "Rooms" on its page, and the page of each one.

    GET  /ui/services/<id>/rooms/new                 Add New; with ?copy=<key>, a new room with the lines of this one
    POST /ui/services/<id>/rooms/new                 its button Save
    GET  /ui/services/<id>/rooms/<key>               one room: its scenes, its devices
    POST /ui/services/<id>/rooms/<key>/save
    GET, POST /ui/services/<id>/rooms/<key>/delete   the question, then the deletion
    GET, POST /ui/services/<id>/rooms/<key>/scenes   Add Scenes: the scenes and the lights of Home Assistant
    GET, POST /ui/services/<id>/rooms/<key>/devices  Add Devices
    GET  /ui/icons/<key>                             an icon, as the phones show it

Add Room, Add Scenes and Add Devices save the page that they are on first. Home Assistant is only read here: what it says is used to
choose, and to show what no longer works. A room is kept when its server does not answer.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route
from voiceapps_client import Session, forms, lists, texts
from voiceapps_client.forms import Cell, Fact, Field, Grid, Group, Row
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import SAVE, Button, add_new, cancel, delete, list_buttons
from voiceapps_client.systems import System, SystemProblem

from voicepsm import icons, rooms
from voicepsm.homeassistant import unsafe
from voicepsm.phone.texts import TEXTS
from voicepsm.phone.xml import LONGEST_TITLE
from voicepsm.rooms import NOTHING, START, SWITCH, SWITCH_OFF, SWITCHED, Entity, Line, Room, States
from voicepsm.store import Service
from voicepsm.web.common import DELETE, FORM_FIELDS, SERVICE, WHOLE, IconCell, IconRow, Table, Tick, path_of
from voicepsm.web.menus import in_order

log = logging.getLogger(__name__)

TITLE = "Room Configuration"
TOPIC = "rooms"
STATES_SECONDS = 5  # for Home Assistant, when a page is opened
MEMBERS = 8  # of a group of lights, named on the page

NAME = Field("name", "Name", required=True, size=32, longest=LONGEST_TITLE,
             help="In the list of the rooms, and at the top of the phone's screen. No other room of the service has it.")
ICON = Field("icon", "Icon", "choice", tuple((key, name) for key, (name, _draws) in icons.ROOMS.items()),
             help="In the list of the rooms, on the models that show icons.")
SERVER = Field("server", "Home Assistant Server", "choice", required=True,
               help="One of those that are set in Voice Apps Administration, System > Connected Systems. It cannot change once the room has "
                    "scenes or devices, which are this server's.")
ORDER = Field("order", "Order", help="The place of the line on the phones. Save puts the lines in the order of these numbers.")
LINE_ICON = Field("line-icon", "Icon", help="PSM proposes one. The icon of a device says whether it is on, off, or not available.")
TEXT = Field("line-text", "Text on the Phone", help="PSM proposes the name of Home Assistant, without the one of the room.")
PRESS = Field("press", "When Pressed", help="What the phone does. A light is switched on or off. A switch, a fan or a toggle is added with "
              "“Nothing”, as it may open a gate or cut a heater: choose “Switch On or Off” if the phones may do it. A sensor is only shown.")
FIELDS = (NAME, ICON, SERVER)
IN_HELP = (NAME, ICON, dataclasses.replace(SERVER, kind="text"))  # without "Allowed values": they are the ones of Voice Apps
LINE_FIELDS = (ORDER, LINE_ICON, TEXT, PRESS)

NO_SERVER = "No Home Assistant server is set in Voice Apps Administration, System > Connected Systems."
SERVER_GONE = "The Home Assistant server of this room was deleted in Voice Apps: choose another one. The lines that it does not know stay dark."
MOST_ROOMS = f"{rooms.MOST_ROOMS} rooms at most."
COPIED_GONE = ("Add failed. The room that this page copied was deleted while this page was open. The page is empty now: fill it in, then "
               "click Save.")
NEEDS_A_SCENE = "A light is only switched off here, and the first line of the phones never does it: the list needs a scene too."
UNKNOWN = ("Home Assistant does not say what these scenes control. A scene may also open a lock or stop an alarm: look at it in Home "
           "Assistant first. Add them?")
NOTHING_YET = "What is added with “Nothing” is only shown: choose “Switch On or Off” if the phones may switch it, then click Save."
EVERYWHERE = "With “On All Phones”, every phone of CUCM can control the house."


@dataclass(frozen=True)
class Part:
    """One of the two lists of a room."""

    key: str  # of Room, and the end of the address of its "Add"
    name: str  # of one line
    names: str
    legend: str  # of the list to choose from
    icons: tuple[tuple[str, str], ...]
    domains: tuple[str, ...]
    most: int
    about: str

    def lines(self, room: Room) -> tuple[Line, ...]:
        return getattr(room, self.key)

    def fields(self, number: int, line: Line) -> dict[str, Field]:
        """Of a row of the table: "scenes.3.text" for the third one."""
        key, said = f"{self.key}.{number}", f"{self.name} {number}:"
        out = {"order": Field(f"{key}.order", f"{said} Order", "optint", size=3, longest=3, low=0, high=999),
               "icon": Field(f"{key}.icon", f"{said} Icon", "choice", self.icons),
               "text": Field(f"{key}.text", f"{said} Text on the Phone", required=True, size=24, longest=rooms.LONGEST_TEXT)}
        if self is DEVICES and line.domain in SWITCHED:
            out["press"] = Field(f"{key}.press", f"{said} When Pressed", "choice",
                                 tuple((press, rooms.WHEN_PRESSED[press]) for press in (SWITCH, NOTHING)))
        return out

    @property
    def remove(self) -> str:
        """The name of its check boxes."""
        return f"remove-{self.key}"


SCENES = Part("scenes", "Scene", "Scenes", "Scenes and Lights", tuple((key, name) for key, (name, _d) in icons.SCENES.items()), rooms.STARTED,
              rooms.MOST_SCENES, "On the phones, line 1 of the room, “Scenes”, opens this list. A light added here is only switched off.")
DEVICES = Part("devices", "Device", "Devices", "Devices", tuple((key, name) for key, (name, _d) in icons.DEVICES.items()), rooms.SHOWN,
               rooms.MOST_DEVICES, "On the phones, after the line “Scenes” of the room.")
PARTS = (SCENES, DEVICES)


def order_field(number: int) -> Field:
    """Of the table of the rooms."""
    return Field(f"rooms.{number}.order", f"Room {number}: Order", "optint", size=3, longest=3, low=0, high=999)


def ticked(form: Any, name: str) -> set[int]:
    return {int(value) for value in form.getlist(name) if re.fullmatch(r"[0-9]{1,3}", str(value))}


class RoomPages:
    """(a part of Views)"""

    def room_routes(self) -> list[Route]:
        at = f"/ui{SERVICE.path}/{{id:number}}/rooms"
        out = [
            Route(f"{at}/new", self.new_room),
            Route(f"{at}/new", self.save_new_room, methods=["POST"]),
            Route(f"{at}/{{key:str}}", self.room),
            Route(f"{at}/{{key:str}}/save", self.save_room, methods=["POST"]),
            Route(f"{at}/{{key:str}}/delete", self.ask_delete_room),
            Route(f"{at}/{{key:str}}/delete", self.delete_room, methods=["POST"]),
            Route("/ui/icons/{key:str}", self.house_icon),
        ]
        for part in PARTS:
            out += [Route(f"{at}/{{key:str}}/{part.key}", partial(self._more_lines, part)),
                    Route(f"{at}/{{key:str}}/{part.key}", partial(self._add_lines, part), methods=["POST"])]
        return out

    async def house_icon(self, request: Request) -> Response:
        found = await asyncio.to_thread(icons.icon, request.path_params["key"])
        if found is None:
            return PlainTextResponse("no such icon", 404)
        return Response(found, media_type="image/png", headers={**self._headers, "Cache-Control": "private, max-age=3600"})

    async def go(self, request: Request) -> Response:
        """Related Links of a room lead to its service."""
        service = re.fullmatch(r"service:([0-9]{1,9})", request.query_params.get("to", ""))
        return self._redirect(f"{SERVICE.path}/{int(service[1])}") if service and self._https(request) else await super().go(request)

    # ----- on the page of the service -----------------------------------------------------------------------------------

    def _rooms_group(self, service: Service, typed: forms.Typed | None, away: Iterable[int]) -> Table:
        cells, away = [], set(away)
        for number, room in enumerate(rooms.rooms_of(service), start=1):
            system, field = self.state.settings.system(room.server), order_field(number)
            shown, error = (typed.texts.get(field.key, ""), typed.errors.get(field.key, "")) if typed else (str(number), "")
            cells.append([Row(field, shown, error),
                          IconCell(room.name, to=self._room_path(service, room) if service.id else "", picture=icons.key_of(room.icon)),
                          len(room.scenes), len(room.devices), system.name if system else Cell("deleted in Voice Apps", icon="warning"),
                          Tick("remove-room", str(number), f"Remove {room.name}", number in away)])
        return Table("Rooms", columns=("Order", "Name", "Scenes", "Devices", "Home Assistant Server", "Remove"), cells=cells,
                     empty="No room yet.", button=Button("Add Room", action="room") if len(cells) < rooms.MOST_ROOMS else None,
                     text=[] if len(cells) < rooms.MOST_ROOMS else [MOST_ROOMS])

    @staticmethod
    def _read_rooms(form: Any, service: Service, typed: forms.Typed) -> list[Room]:
        """Those that stay, in their new order. What was typed goes to `typed`."""
        kept, away = rooms.rooms_of(service), ticked(form, "remove-room")
        orders = [order_field(number) for number in range(1, len(kept) + 1)]
        read = forms.read(orders, form)
        for number in away:
            read.errors.pop(order_field(number).key, None)
        typed.texts |= read.texts
        typed.errors |= read.errors
        typed.absent |= read.absent
        return in_order([(number, read.values.get(field.key), room) for number, (field, room) in
                         enumerate(zip(orders, kept, strict=True), start=1) if number not in away])

    # ----- one room ---------------------------------------------------------------------------------------------------

    @staticmethod
    def _room_path(service: Service, room: Room) -> str:
        return f"{path_of(service.ref)}/rooms/{room.key or 'new'}"

    def _house_service(self, request: Request) -> Service | None:
        service = self.state.store.catalog().services.get(request.path_params["id"])
        return service if service and service.template == rooms.TEMPLATE else None

    def _no_room(self, session: Session, service: Service | None, request: Request) -> Response:
        if service is None:
            return self._no_record(session, SERVICE, request.path_params["id"])
        return self.missing(session, title=TITLE, key=request.path_params["key"], topic=TOPIC, related=self._back_to(service))

    @staticmethod
    def _back_to(service: Service) -> list[tuple[str, str]]:
        return [(service.ref, "Back To Service"), (SERVICE.topic, "Back To Find/List")]

    async def _house(self, server: str, *, now: bool = False) -> tuple[System | None, States | None, str]:
        """(the server of a room, its states, why there are none). `now`: not those of a minute ago."""
        system = next((one for one in self.state.houses if one.id == server), None)
        if system is None:
            return None, None, ""
        try:
            house = self.state.house
            return system, await (house.states(system, 10) if now else house.recent(system, STATES_SECONDS)), ""
        except SystemProblem as problem:
            return system, None, str(problem)

    def _server_row(self, room: Room, shown: str, error: str) -> Row | Fact:
        system = next((one for one in self.state.houses if one.id == room.server), None)
        if system and (room.scenes or room.devices):
            return Fact(SERVER.label, system.name)
        return Row(self._server_field(), shown, error)

    def _server_field(self) -> Field:
        houses = tuple((one.id, one.name) for one in self.state.houses)
        return dataclasses.replace(SERVER, choices=houses if len(houses) == 1 else (("", "-- Not Selected --"), *houses))

    def _may_change_server(self, room: Room) -> bool:
        return isinstance(self._server_row(room, "", ""), Row)

    def _room_page(self, session: Session, service: Service, room: Room, states: States | None, status: int = 200, *,
                   typed: forms.Typed | None = None, away: dict[str, set[int]] | None = None, copy: Room | None = None,
                   messages: Iterable[tuple[str, str]] = ()) -> Response:
        """`room`: as it is saved; a new one has no key. `copy`: the room that a new one is a copy of. `typed` and `away`: of a form that
        is refused, shown again: what was typed, the rows that were ticked."""
        houses = self.state.houses
        shown: dict[str, Any] = {"name": room.name, "icon": room.icon,
                                 "server": room.server if any(one.id == room.server for one in houses) else
                                 houses[0].id if len(houses) == 1 else ""}
        errors: dict[str, str] = {}
        if typed is not None:
            shown, errors = {**shown, **typed.texts}, typed.errors
        info: list[Any] = [Row(NAME, shown["name"], errors.get("name", "")),
                           IconRow(ICON, shown["icon"], errors.get("icon", ""), picture=icons.key_of(room.icon)),
                           self._server_row(room, shown["server"], errors.get("server", "")),
                           Fact("Service", service.name, to=path_of(service.ref))]
        messages, groups = list(messages), [Group("Room Information", info)]
        if errors:
            wanted = [*FIELDS, *(field for part in PARTS for n, line in enumerate(part.lines(room), start=1)
                                 for field in part.fields(n, line).values())]
            messages.append(("error", forms.refused(errors, wanted, new=not room.key)))
        if not houses:
            messages.append(("warning", NO_SERVER))
        common: dict[str, Any] = {"title": TITLE, "topic": TOPIC, "related": self._back_to(service)}
        new = f"{path_of(service.ref)}/rooms/new"
        if not room.key:
            return self.page("record.html", session, status, new=True, buttons=[SAVE], save=new, groups=groups, messages=messages,
                             hidden={"copy": copy.key, "copied": forms.digest(copy)} if copy else {}, **common)
        if houses and room.server and all(one.id != room.server for one in houses):
            messages.append(("warning", SERVER_GONE))
        groups += [self._lines_group(service, room, part, states, shown, errors, (away or {}).get(part.key, set())) for part in PARTS]
        path = self._room_path(service, room)
        focus = next((forms.Field(key, "").name for key in shown if key in errors), None)
        return self.page("record.html", session, status, save=f"{path}/save", digest=forms.digest(room), groups=groups, focus=focus,
                         buttons=[SAVE, delete(f"{path}/delete"), Button("Copy", "copy", to=f"{new}?copy={room.key}"), add_new(new)],
                         messages=messages, **common)

    def _lines_group(self, service: Service, room: Room, part: Part, states: States | None, shown: dict[str, Any], errors: dict[str, str],
                     away: set[int]) -> Table:
        cells = []
        for number, line in enumerate(part.lines(room), start=1):
            entity = states.get(line.entity) if states is not None else None
            fields = part.fields(number, line)
            saved = {"order": str(number), "icon": line.icon, "text": line.text, "press": line.press}
            row = {key: Row(field, shown.get(field.key, saved[key]), errors.get(field.key, "")) for key, field in fields.items()}
            state = entity.state if part is DEVICES and entity and entity.state in (icons.ON, icons.OFF) else ""
            drawn = icons.key_of(line.icon, icons.LOST if states is not None and (entity is None or not entity.answers) else state)
            cells.append([row["order"], IconRow(row["icon"].field, row["icon"].text, row["icon"].error, picture=drawn), row["text"],
                          Cell(entity.name if entity else line.name, more=(Cell(line.entity, fixed=True), *self._hints(line, states))),
                          row.get("press") or rooms.WHEN_PRESSED[line.press],
                          Tick(part.remove, str(number), f"Remove {line.text}", number in away)])
        full = len(cells) >= part.most
        return Table(part.names, columns=("Order", "Icon", TEXT.label, "Entity", PRESS.label, "Remove"), cells=cells,
                     empty=f"No {part.name.lower()} yet.", text=[part.about, *([f"{part.most} lines at most."] if full else [])],
                     button=None if full or not room.server else Button(f"Add {part.names}", action=part.key))

    @staticmethod
    def _hints(line: Line, states: States | None) -> list[Cell]:
        """Under the name of an entity: what is wrong with it now, or what it switches off."""
        if states is None:
            return []
        entity = states.get(line.entity)
        if entity is None:
            return [Cell("Not in Home Assistant now", icon="warning")]
        if not entity.answers:
            return [Cell("Not available now", icon="warning")]
        if line.press == START and (why := unsafe(entity, states, line.agreed)):
            return [Cell(f"The phones cannot start it: {why}", icon="warning")]
        if line.press == SWITCH_OFF and (lights := rooms.lights_of(entity, states)):
            more = len(lights) - MEMBERS
            return [Cell(f"Switches off: {', '.join(lights[:MEMBERS])}{f', and {more} more' if more > 0 else ''}")]
        return []

    async def room(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        service = self._house_service(request)
        room = rooms.room_of(service, request.path_params["key"]) if service else None
        if room is None:
            return self._no_room(session, service, request)
        _system, states, problem = await self._house(room.server)
        return self._room_page(session, service, room, states, messages=[("warning", problem)] if problem else [])

    async def new_room(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        service = self._house_service(request)
        if service is None:
            return self._no_room(session, service, request)
        if len(rooms.rooms_of(service)) >= rooms.MOST_ROOMS:
            session.flash.append(("error", MOST_ROOMS))
            return self._redirect(path_of(service.ref))
        model = rooms.room_of(service, str(request.query_params.get("copy") or ""))
        if model is None:
            return self._room_page(session, service, Room(), None)
        return self._room_page(session, service, self._copy_room(model), None, copy=model, messages=[
            ("info", f"This is a copy of “{model.name}”, with its scenes and its devices, without its name.")])

    @staticmethod
    def _copy_room(room: Room) -> Room:
        return dataclasses.replace(room, key="", name="")

    # ----- the writes -------------------------------------------------------------------------------------------------

    async def save_new_room(self, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}"
        session, form, refused = await self._posted(request, back=back)
        if refused is not None:
            return refused
        service = self._house_service(request)  # from here to the write, nothing else runs
        if service is None:
            return self._no_room(session, service, request)
        copy, room = None, Room()
        if "copy" in form:
            copy = rooms.room_of(service, str(form.get("copy")))
            if copy is None:
                return self._room_page(session, service, Room(), None, 409, messages=[("error", COPIED_GONE)])
            room = self._copy_room(copy)
            if form.get("copied") != forms.digest(copy):
                return self._room_page(session, service, room, None, 409, copy=copy, messages=[
                    ("error", texts.changed_meanwhile(f"“{copy.name}”", service.set_by))])
        if len(rooms.rooms_of(service)) >= rooms.MOST_ROOMS:
            session.flash.append(("error", MOST_ROOMS))
            return self._redirect(back)
        typed = forms.read([NAME, ICON, *([self._server_field()] if self._may_change_server(room) else [])], form)
        if self._incomplete(room, typed, form):
            return self._refuse(400, "The form is not complete.")
        self._check_name(service, room, typed)
        if typed.errors:
            return self._room_page(session, service, room, None, 400, typed=typed, copy=copy)
        room = self._on_its_server(dataclasses.replace(room, key=rooms.new_key(), **typed.values), room.server)
        self._write_rooms(session, service, [*rooms.rooms_of(service), room], f"added the room “{room.name}” to")
        session.flash.append(("info", texts.ADDED))
        return self._redirect(self._room_path(service, room))

    async def save_room(self, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}/rooms/{request.path_params['key']}"
        session, form, refused = await self._posted(request, back=back, max_fields=FORM_FIELDS)
        if refused is not None:
            return refused
        service = self._house_service(request)
        known = rooms.room_of(service, request.path_params["key"]) if service else None
        # Before the last look at the room: from there to the write, nothing else runs.
        _system, states, _problem = await self._house(known.server if known else "")
        service = self._house_service(request)
        room = rooms.room_of(service, request.path_params["key"]) if service else None
        if room is None:
            return self._no_room(session, service, request)
        if form.get("digest") != forms.digest(room):
            return self._room_page(session, service, room, states, 409, messages=[
                ("error", texts.changed_meanwhile("This room", service.set_by))])
        rows = {part.key: [part.fields(n, line) for n, line in enumerate(part.lines(room), start=1)] for part in PARTS}
        away = {part.key: ticked(form, part.remove) for part in PARTS}
        typed = forms.read([NAME, ICON, *([self._server_field()] if self._may_change_server(room) else []),
                            *(field for fields in rows.values() for row in fields for field in row.values())], form)
        if self._incomplete(room, typed, form):
            return self._refuse(400, "The form is not complete.")
        for part in PARTS:  # what is wrong in a line that goes away does not matter
            for number in away[part.key] & set(range(1, len(rows[part.key]) + 1)):
                for field in rows[part.key][number - 1].values():
                    typed.errors.pop(field.key, None)
        self._check_name(service, room, typed)
        if typed.errors:
            return self._room_page(session, service, room, states, 400, typed=typed, away=away)
        new = dataclasses.replace(room, **{field.key: typed.values[field.key] for field in FIELDS if field.key in typed.values}, **{
            part.key: self._new_lines(part.lines(room), rows[part.key], typed, away[part.key]) for part in PARTS})
        new = self._on_its_server(dataclasses.replace(new, scenes=rooms.lights_last(new.scenes)), room.server)
        if new.scenes and new.scenes[0].press == SWITCH_OFF:
            return self._room_page(session, service, room, states, 400, typed=typed, away=away, messages=[
                ("error", f"Update failed. {NEEDS_A_SCENE}")])
        opens = next((part for part in PARTS if form.get("action") == part.key), None)
        if new != room:
            self._write_rooms(session, service, [new if one.key == room.key else one for one in rooms.rooms_of(service)],
                              f"changed the room “{new.name}” of")
            session.flash.append(("info", texts.UPDATED))
        elif opens is None:
            session.flash.append(("info", texts.NO_CHANGE))
        return self._redirect(f"{back}/{opens.key}" if opens else back)

    @staticmethod
    def _incomplete(room: Room, typed: forms.Typed, form: Any) -> bool:
        """Did a part of the form not arrive? The server of a room with lines is a field only once it was deleted in Voice Apps: this may
        have happened while the page was open. The room then keeps it, and its page says so."""
        if room.scenes or room.devices:
            typed.absent.discard(SERVER.key)
        return bool(typed.absent) or WHOLE not in form

    @staticmethod
    def _on_its_server(room: Room, before: str) -> Room:
        """An administrator accepted a scene that does not say what it controls: this one, of the server `before`, and not the one that
        has the same name on another server."""
        if room.server == before:
            return room
        return dataclasses.replace(room, scenes=tuple(dataclasses.replace(line, agreed=False) for line in room.scenes))

    @staticmethod
    def _new_lines(lines: Sequence[Line], rows: Sequence[dict[str, Field]], typed: forms.Typed, away: set[int]) -> tuple[Line, ...]:
        kept = []
        for number, (line, fields) in enumerate(zip(lines, rows, strict=True), start=1):
            if number in away:
                continue
            values = {key: typed.values[field.key] for key, field in fields.items()}
            kept.append((number, values.pop("order"), dataclasses.replace(line, **values)))
        return tuple(in_order(kept))

    @staticmethod
    def _check_name(service: Service, room: Room, typed: forms.Typed) -> None:
        name = str(typed.values.get(NAME.key, "")).casefold()
        if name and any(one.name.casefold() == name for one in rooms.rooms_of(service) if one.key != room.key):
            typed.errors[NAME.key] = texts.not_unique(NAME.label)

    def _write_rooms(self, session: Session, service: Service, new: Iterable[Room], what: str) -> None:
        self.state.store.save_service(rooms.with_rooms(service, new), session.userid)
        log.info("%s %s the service %d (%s)", session.userid, what, service.id, service.name)

    async def ask_delete_room(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        service = self._house_service(request)
        room = rooms.room_of(service, request.path_params["key"]) if service else None
        if room is None:
            return self._no_room(session, service, request)
        path = self._room_path(service, room)
        return self.question(session, title=TITLE, question=texts.delete_one("Room"), button=DELETE, path=f"{path}/delete", back=path,
                             topic=TOPIC, related=self._back_to(service), legend="Room Information", facts=[
                                 Fact("Name", room.name), Fact("Service", service.name), Fact("Scenes", len(room.scenes)),
                                 Fact("Devices", len(room.devices))])

    async def delete_room(self, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}"
        session, _form, refused = await self._posted(request, back=back)
        if refused is not None:
            return refused
        service = self._house_service(request)
        room = rooms.room_of(service, request.path_params["key"]) if service else None
        if room is None:
            return self._no_room(session, service, request)
        self._write_rooms(session, service, [one for one in rooms.rooms_of(service) if one.key != room.key],
                          f"deleted the room “{room.name}” of")
        session.flash.append(("info", texts.DELETED))
        return self._redirect(back)

    # ----- Add Scenes, Add Devices ------------------------------------------------------------------------------------

    def _said_now(self, entity: Entity) -> str:
        """The column State Now."""
        if not entity.answers:
            return "not available"
        if entity.domain == "scene":
            return "never started" if entity.state == "unknown" else f"started {self.when(entity.state)}"
        return f"{entity.state} {entity.attributes.get('unit_of_measurement') or ''}".strip()

    async def _more_lines(self, part: Part, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        service = self._house_service(request)
        room = rooms.room_of(service, request.path_params["key"]) if service else None
        if room is None:
            return self._no_room(session, service, request)
        system, states, problem = await self._house(room.server)
        path = f"{self._room_path(service, room)}/{part.key}"
        listing = lists.listing(request.query_params, session.lists, f"add {part.key} {room.key}", path=path, search=("name", "id", "type"),
                                columns=(Column("name", "Name"), Column("id", "Entity ID"), Column("type", "Type"), Column("now", "State Now")))
        there = {line.entity for line in part.lines(room)}
        offered = [one for one in (states or {}).values() if one.domain in part.domains and one.id not in there]
        shown = listing.show(offered, {"name": lambda e: e.name, "id": lambda e: e.id, "type": lambda e: rooms.TYPES[e.domain],
                                       "now": self._said_now})
        rows = [ListRow([one.name, one.id, rooms.TYPES[one.domain], self._said_now(one)], key=one.id) for one in shown]
        buttons = [b for b in list_buttons(listing, select=True) if b.word != "Delete Selected"]
        if rows:
            buttons.append(Button("Add Selected", "new", action="add", form="listform"))
        return self.page("voiceapps/findlist.html", session, title=f"Add {part.names} to “{room.name}”", topic=TOPIC, name=part.legend,
                         object=part.legend, listing=listing, rows=rows, selected=path, buttons=[*buttons, cancel(self._room_path(service, room))],
                         empty="Home Assistant was not read." if states is None else f"No other {part.name.lower()} in Home Assistant.",
                         messages=[*listing.result, *([("error", problem or (NO_SERVER if not self.state.houses else SERVER_GONE))]
                                                      if states is None else [])])

    async def _add_lines(self, part: Part, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}/rooms/{request.path_params['key']}"
        session, form, refused = await self._posted(request, back=back)
        if refused is not None:
            return refused
        service = self._house_service(request)
        known = rooms.room_of(service, request.path_params["key"]) if service else None
        system, states, problem = await self._house(known.server if known else "", now=True)
        service = self._house_service(request)  # from here to the write, nothing else runs
        room = rooms.room_of(service, request.path_params["key"]) if service else None
        if room is None:
            return self._no_room(session, service, request)
        again = f"{back}/{part.key}"
        if states is None or system is None or system.id != room.server:
            session.flash.append(("error", f"Add failed. {problem or NO_SERVER}"))
            return self._redirect(again)
        there = {line.entity for line in part.lines(room)}
        chosen = [states[id] for id in dict.fromkeys(lists.selected(form))
                  if id in states and states[id].domain in part.domains and id not in there]
        refusals = [("error", f"“{one.name}” was not added: {why}.") for one in chosen if one.domain == "scene"
                    and (why := unsafe(one, states, True))]
        chosen = [one for one in chosen if one.domain != "scene" or not unsafe(one, states, True)]
        if not chosen:
            session.flash += refusals or [("error", texts.none_selected(part.legend))]
            return self._redirect(again)
        unsure = [one for one in chosen if one.domain == "scene" and not rooms.says_what(one)]
        if unsure and form.get("action") != "yes":  # the button of the question
            return self.question(session, title=TITLE, question=UNKNOWN, button=Button("Add", "new"), path=again, back=again, topic=TOPIC,
                                 related=self._back_to(service), messages=refusals, hidden={"selected": [one.id for one in chosen]},
                                 groups=[Group("Scenes", grid=Grid(("Name", "Entity ID"), [(one.name, one.id) for one in unsure]))])
        language = TEXTS[self.state.options["phones.language"]]
        new = [rooms.line_for(one, room, scene=part is SCENES, all_off=language["all_off"], agreed=one in unsure) for one in chosen]
        lines = (*part.lines(room), *new)
        lines = rooms.lights_last(lines) if part is SCENES else lines
        if len(lines) > part.most:
            session.flash.append(("error", f"Add failed. A room has {part.most} {part.names.lower()} at most."))
            return self._redirect(again)
        if part is SCENES and lines[0].press == SWITCH_OFF:
            session.flash.append(("error", f"Add failed. {NEEDS_A_SCENE}"))
            return self._redirect(again)
        self._write_rooms(session, service, [dataclasses.replace(one, **{part.key: lines}) if one.key == room.key else one
                                             for one in rooms.rooms_of(service)],
                          f"added {', '.join(line.entity for line in new)} to the room “{room.name}” of")
        session.flash += [*refusals, ("info", texts.UPDATED)]
        if any(line.press == NOTHING and line.domain in SWITCHED for line in new):
            session.flash.append(("info", NOTHING_YET))
        return self._redirect(back)
