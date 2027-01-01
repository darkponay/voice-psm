"""The rooms of a service of Home Assistant: the group "Rooms" on its page, and the page of each one.

    GET  /ui/services/<id>/rooms/new                 Add New; with ?copy=<key>, a new room with the lines of this one
    POST /ui/services/<id>/rooms/new                 its button Save
    GET  /ui/services/<id>/rooms/<key>               one room: its scenes, its devices, what is to check
    POST /ui/services/<id>/rooms/<key>/save
    GET, POST /ui/services/<id>/rooms/<key>/delete   the question, then the deletion
    GET, POST /ui/services/<id>/rooms/<key>/scenes   Add Scenes: the scenes and the lights of Home Assistant
    GET, POST /ui/services/<id>/rooms/<key>/devices  Add Devices
    GET  /ui/icons/<key>                             an icon, as the phones show it

Add Room, Add Scenes and Add Devices save the page that they are on first. Home Assistant is only read here: what it says is used to
choose, and to show what no longer works. A room is kept when its server does not answer.

A room that Home Assistant fills (automatic.py) has the same page. It may change while the page is open: the fields carry the name of
their line, not its number, and a Save says whether it is Home Assistant or an administrator who changed the room.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import Any

from starlette.datastructures import FormData
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route
from voiceapps_client import Session, forms, lists, texts
from voiceapps_client.forms import Cell, Fact, Field, Grid, Group, Row
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import SAVE, Button, add_new, cancel, delete, list_buttons
from voiceapps_client.systems import System, SystemProblem

from voicepsm import automatic, icons, rooms
from voicepsm.automatic import ALL_THE_LIGHTS, Filled, Rooms
from voicepsm.homeassistant import unsafe
from voicepsm.phone.xml import LONGEST_TITLE
from voicepsm.rooms import ALL_LIGHTS, NOTHING, ONE_ROOM, START, SWITCH, SWITCH_OFF, SWITCHED, Entity, Line, Room, States
from voicepsm.store import Service
from voicepsm.web.common import DELETE, FORM_FIELDS, SERVICE, WHOLE, IconCell, IconRow, Table, Tick, path_of, shown_by, shows_it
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
AREA = Field("area", "Home Assistant Area", "choice",
             help="The room of Home Assistant that fills this one: what changes there changes here. “< None >”: the room is filled by hand, and "
                  "keeps the lines that it has. A room of Home Assistant that fills another room of the service is not offered. Only for a "
                  "server that is ticked in Automatic Rooms, on the page of the service.")
ORDER = Field("order", "Order", help="The place of the line on the phones. Save puts the lines in the order of these numbers.")
LINE_ICON = Field("line-icon", "Icon", help="PSM proposes one. The icon of a device says whether it is on, off, or not available.")
TEXT = Field("line-text", "Text on the Phone", help="PSM proposes the name of Home Assistant, without the one of the room. In a room that "
             "Home Assistant fills, an empty text comes back to it.")
PRESS = Field("press", "When Pressed", help="What the phone does. A light is switched on or off. A switch, a fan or a toggle is added with "
              "“Nothing”, as it may open a gate or cut a heater: choose “Switch On or Off” if the phones may do it. A sensor is only shown.")
FIELDS = (NAME, ICON, SERVER, AREA)
IN_HELP = (NAME, ICON, *(replace(field, kind="text") for field in (SERVER, AREA)))  # without "Allowed values": they are the ones of Voice Apps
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
EVERYWHERE_ROOM = "With “On All Phones”, every phone of CUCM can control this room."
NOT_READ = "The rooms of Home Assistant were not read yet: this room cannot change before. Open this page again in a minute."
LIST_CHANGED = ("Update failed. Home Assistant changed the lines of this room while this page was open. What you typed is still here: look at "
                "the lines again, then click Save.")
TICKS_FIRST = "Save what is ticked in To Check first."
NO_LONGER = "It can no longer be chosen."
OTHER_SERVER = "This room is of another server."
TO_CHECK = "In this room in Home Assistant. Tick what the phones may have, then Save."
BACK_AGAIN = "Home Assistant does not bring it back by itself: Add Room does, with what you changed in it."
NO_AREA = "< None >"
BY_HAND, BY_HOME_ASSISTANT = "Hand", "Home Assistant"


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

    def fields(self, number: int, line: Line, room: Filled) -> dict[str, Field]:
        """Of a row of the table. Their names hold the name of the line, as its number may be another one's when the form comes."""
        key, said = f"{self.key}.{short(line.id)}", f"{self.name} {number}:"
        out = {"order": Field(f"{key}.order", f"{said} Order", "optint", size=3, longest=3, low=0, high=999),
               "icon": Field(f"{key}.icon", f"{said} Icon", "choice", self.icons),
               "text": Field(f"{key}.text", f"{said} Text on the Phone", required=not room.follows or line.id not in room.base.get(self.key, {}),
                             size=24, longest=rooms.LONGEST_TEXT)}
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


def short(text: str) -> str:
    """The id of a line, as the names of the fields can hold it; or what a field showed."""
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def order_fields(house: Rooms) -> list[Field]:
    """Of the table of the rooms."""
    return [Field(f"rooms.{one.room.key}.order", f"Room {number}: Order", "optint", size=3, longest=3, low=0, high=999)
            for number, one in enumerate(house.every, start=1)]


def ticked(form: Any, name: str) -> set[str]:
    return {str(value) for value in form.getlist(name)}


def counted(number: int, one: str, several: str) -> str:
    return f"{number} {one if number == 1 else several}"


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

    def _rooms_group(self, house: Rooms, typed: forms.Typed | None, away: Iterable[str]) -> Table:
        cells, away, service = [], set(away), house.service
        for number, (one, field) in enumerate(zip(house.every, order_fields(house), strict=True), start=1):
            room, system = one.room, self.state.settings.system(one.room.server)
            shown, error = (typed.texts.get(field.key, str(number)), typed.errors.get(field.key, "")) if typed else (str(number), "")
            cells.append([Row(field, shown, error),
                          IconCell(room.name, to=self._room_path(service, room) if service.id else "", picture=icons.key_of(room.icon)),
                          len(room.scenes), len(room.devices), one.to_check or "", BY_HOME_ASSISTANT if one.follows else BY_HAND,
                          system.name if system else Cell("deleted in Voice Apps", icon="warning"),
                          Tick("remove-room", room.key, f"Remove {room.name}", room.key in away)])
        return Table("Rooms", columns=("Order", "Name", "Scenes", "Devices", "To Check", "Filled By", "Home Assistant Server", "Remove"),
                     cells=cells, empty="No room yet.", button=Button("Add Room", action="room") if len(cells) < rooms.MOST_ROOMS else None,
                     text=self._about_rooms(house))

    @staticmethod
    def _about_rooms(house: Rooms) -> list[str]:
        """Under the table: what is not on the phones, and why."""
        out = []
        readings = [house.readings[server] for server in house.automatic if server in house.readings]
        alone = [counted(number, one, several) for one, several in (("scene", "scenes"), ("light", "lights"))
                 if (number := sum(reading.nowhere(one) for reading in readings))]
        if alone:
            out.append(f"In no room of Home Assistant: {', '.join(alone)}. They do not come here by themselves.")
        if any(one.empty for one in house.every):
            out.append("A room that Home Assistant fills is on the phones once it has a scene or a device.")
        if house.gone:
            names = ", ".join(room.name or room.changes.called for room in house.gone)
            out.append(f"Deleted in Home Assistant, and no longer on the phones: {names}. What you changed there is kept, for the day it comes back.")
        if house.left:
            out.append(f"{MOST_ROOMS} These ones have no place on the phones: {', '.join(room.name for room in house.left)}.")
        elif len(house.every) >= rooms.MOST_ROOMS:
            out.append(MOST_ROOMS)
        return out

    @staticmethod
    def _read_rooms(form: Any, house: Rooms, typed: forms.Typed) -> tuple[list[str], set[str]]:
        """(the keys of the rooms that stay, in their new order; those of the others). What was typed goes to `typed`."""
        fields, away = order_fields(house), ticked(form, "remove-room")
        keys = [one.room.key for one in house.every]
        read = forms.read(fields, form)
        for key, field in zip(keys, fields, strict=True):
            if key in away:
                read.errors.pop(field.key, None)
        typed.texts |= read.texts
        typed.errors |= read.errors
        typed.absent |= read.absent
        return in_order([(number, read.values.get(field.key), key) for number, (field, key) in
                         enumerate(zip(fields, keys, strict=True), start=1) if key not in away]), away & set(keys)

    # ----- one room ---------------------------------------------------------------------------------------------------

    @staticmethod
    def _room_path(service: Service, room: Room) -> str:
        return f"{path_of(service.ref)}/rooms/{room.key or 'new'}"

    def _house_service(self, request: Request) -> Rooms | None:
        service = self.state.store.catalog().services.get(request.path_params["id"])
        return self.state.rooms(service) if service and service.template == rooms.TEMPLATE else None

    def _this_room(self, request: Request) -> tuple[Rooms | None, Filled | None]:
        house = self._house_service(request)
        return house, house.get(request.path_params["key"]) if house else None

    def _no_room(self, session: Session, house: Rooms | None, request: Request) -> Response:
        if house is None:
            return self._no_record(session, SERVICE, request.path_params["id"])
        return self.missing(session, title=TITLE, key=request.path_params["key"], topic=TOPIC, related=self._back_to(house.service))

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
        if system and (room.scenes or room.devices or room.area):
            return Fact(SERVER.label, system.name)
        return Row(self._server_field(), shown, error)

    def _server_field(self) -> Field:
        houses = tuple((one.id, one.name) for one in self.state.houses)
        return replace(SERVER, choices=houses if len(houses) == 1 else (("", "-- Not Selected --"), *houses))

    def _may_change_server(self, room: Room) -> bool:
        return isinstance(self._server_row(room, "", ""), Row)

    @staticmethod
    def _area_field(house: Rooms, room: Room) -> Field | None:
        """The rooms of Home Assistant that may fill a room. None: there is nothing to choose, as the service does not follow its server.
        Those of a new room are of all the servers."""
        if room.key:
            areas = house.free_areas(room.server, room)
            return replace(AREA, choices=(("", NO_AREA), *((area.id, area.name) for area in areas))) if areas else None
        found = [(house.servers[server], tuple((f"{server}:{area.id}", area.name) for area in house.free_areas(server)))
                 for server in house.automatic if server in house.servers]
        found = [(name, areas) for name, areas in found if areas]
        if not found:
            return None
        none = (("", NO_AREA),)
        return replace(AREA, choices=(*none, *found[0][1]) if len(found) == 1 else (("", none), *found))

    @staticmethod
    def _seen(house: Rooms, one: Filled, asked: Iterable[str] | None = None) -> tuple[str, str]:
        """(a digest of what is saved of a room, one of the lines that its page shows). `asked`: the short names of the lines that the
        page had, when Home Assistant may have moved some of them since."""
        words, lines = house.words.get(one.room.server, {}), [line.id for part in PARTS for line in part.lines(one.room)]
        names = {short(id) for id in lines} if asked is None else set(asked)
        saved = one.saved and replace(one.saved, changes=replace(one.saved.changes, called=""))  # which a Save of any room renews
        return (forms.digest(saved, one.follows, {id: said for id, said in words.items() if short(id) in names} if one.follows else {}),
                forms.digest(lines))

    @staticmethod
    def _proposed(one: Filled) -> dict[str, str]:
        """For the fields of a room that Home Assistant fills: what they show until somebody changes them. And why each thing of To Check
        waits."""
        if not one.follows or not one.area:
            return {}
        out = {NAME.key: one.name, ICON.key: rooms.room_icon(one.area.name),
               **{f"check.{short(check.line.id)}": f"{check.may} {check.why} {sorted(check.controls)}" for check in one.check}}
        for part in PARTS:
            for number, line in enumerate(part.lines(one.room), start=1):
                fields = part.fields(number, line, one)
                out[fields["order"].key] = str(number)
                if own := one.base[part.key].get(line.id):
                    out |= {fields["text"].key: own.text, fields["icon"].key: own.icon}
        return out

    def _follow_proposals(self, one: Filled, typed: forms.Typed, form: Any) -> bool:
        """Home Assistant may have another name or another place for something since the page was opened: a field that has the one of then
        was not touched, and takes the one of now. Returns whether what is ticked in To Check is as the page said: a scene that controls
        something more since is not what was agreed to."""
        then = dict(said.split(":", 1) for said in str(form.get("proposed") or "").split() if ":" in said)
        proposed = self._proposed(one)
        for key, now in proposed.items():
            if key in typed.values and then.get(key) == short(str(typed.values[key])) != short(now):
                typed.texts[key], typed.values[key] = now, type(typed.values[key])(now)  # the order is a number
        return all(then.get(f"check.{name}") == short(proposed.get(f"check.{name}", "")) for name in ticked(form, "check"))

    @staticmethod
    def _under_their_numbers(one: Filled, form: Any) -> FormData:
        """A line that was just added has no number of Home Assistant before the next reading: on the page that was opened then, its fields
        have the name of its entity ID."""
        lines = [line for part in PARTS for line in part.lines(one.room)]
        names = {short(line.entity): short(line.id) for line in lines}
        for line in lines:  # the same light in the other list may have no number yet: this name is still its own
            names.pop(short(line.id), None)

        def now(text: str) -> str:  # in "proposed", what a field showed comes after its name and a colon
            return re.sub(r"(?<!:)\b[0-9a-f]{10}\b", lambda found: names.get(found[0], found[0]), text)

        return FormData([(now(key), now(str(value)) if key in ("proposed", *(part.remove for part in PARTS)) else value)
                         for key, value in form.multi_items()])

    def _shown_by(self, house: Rooms, room: Room) -> list[Service]:
        """The services that show this room alone."""
        return shown_by(self.state.store.catalog(), house.service.id, room.key)

    def _room_page(self, session: Session, house: Rooms, one: Filled, states: States | None, status: int = 200, *,
                   typed: forms.Typed | None = None, away: Mapping[str, set[str]] | None = None, copy: Filled | None = None,
                   messages: Iterable[tuple[str, str]] = ()) -> Response:
        """`one`: as it is; a new one has no key. `copy`: the room that a new one is a copy of. `typed` and `away`: of a form that is
        refused, shown again: what was typed, the rows that were ticked."""
        houses, room, service = self.state.houses, one.room, house.service
        shown: dict[str, Any] = {"name": room.name, "icon": room.icon, "area": room.area if one.follows else "",
                                 "server": room.server if any(system.id == room.server for system in houses) else
                                 houses[0].id if len(houses) == 1 else ""}
        errors: dict[str, str] = {}
        if typed is not None:
            shown, errors = {**shown, **typed.texts}, typed.errors
        area = self._area_field(house, room) if not copy else None
        info: list[Any] = [Row(self._name_field(one, area), shown["name"], errors.get("name", "")),
                           IconRow(ICON, shown["icon"], errors.get("icon", ""), picture=icons.key_of(room.icon)),
                           self._server_row(room, shown["server"], errors.get("server", "")),
                           *([Row(area, shown["area"], errors.get("area", ""))] if area else []),
                           Fact("Service", service.name, to=path_of(service.ref))]
        messages, groups = list(messages), [Group("Room Information", info)]
        if errors:
            wanted = [*FIELDS, *(field for part in PARTS for n, line in enumerate(part.lines(room), start=1)
                                 for field in part.fields(n, line, one).values())]
            messages.append(("error", forms.refused(errors, wanted, new=not room.key)))
        if not houses:
            messages.append(("warning", NO_SERVER))
        common: dict[str, Any] = {"title": TITLE, "topic": TOPIC, "related": self._back_to(service)}
        new = f"{path_of(service.ref)}/rooms/new"
        if not room.key:
            return self.page("record.html", session, status, new=True, buttons=[SAVE], save=new, groups=groups, messages=messages,
                             hidden={"copy": copy.room.key, "copied": self._seen(house, copy, ())[0]} if copy else {}, **common)
        if shows := self._shown_by(house, room):
            first, *others = (Cell(s.name, to=path_of(s.ref)) for s in shows)
            info.append(Fact("Shown by the Services", first.text, to=first.to, more=tuple(others)))
        if houses and room.server and all(system.id != room.server for system in houses):
            messages.append(("warning", SERVER_GONE))
        if one.follows and not one.area:
            messages.append(("warning", NOT_READ))
        away = away or {}
        groups += [self._lines_group(one, part, states, shown, errors, away.get(part.key, set())) for part in PARTS]
        if one.check:
            groups.append(self._check_group(one, away.get("check", set())))
        path = self._room_path(service, room)
        focus = next((forms.Field(key, "").name for key in shown if key in errors), None)
        return self.page("record.html", session, status, save=f"{path}/save", digest=".".join(self._seen(house, one)), groups=groups, focus=focus,
                         hidden={"proposed": " ".join(f"{key}:{short(said)}" for key, said in self._proposed(one).items())},
                         buttons=[SAVE, delete(f"{path}/delete"), Button("Copy", "copy", to=f"{new}?copy={room.key}"), add_new(new),
                                  Button("Add Service", "new", to=f"{SERVICE.path}/new?template={ONE_ROOM}&room={service.id}:{room.key}")],
                         messages=messages, **common)

    @staticmethod
    def _name_field(one: Filled, area: Field | None) -> Field:
        """A room that Home Assistant fills, or may fill, has the name that it gives when no other is typed."""
        return replace(NAME, required=False) if one.follows or area and not one.room.key else NAME

    def _lines_group(self, one: Filled, part: Part, states: States | None, shown: dict[str, Any], errors: dict[str, str],
                     away: set[str]) -> Table:
        cells, room = [], one.room
        for number, line in enumerate(part.lines(room), start=1):
            entity = states.get(line.entity) if states is not None else None
            fields = part.fields(number, line, one)
            saved = {"order": str(number), "icon": line.icon, "text": line.text, "press": line.press}
            row = {key: Row(field, shown.get(field.key, saved[key]), errors.get(field.key, "")) for key, field in fields.items()}
            state = entity.state if part is DEVICES and entity and entity.state in (icons.ON, icons.OFF) else ""
            lost = states is not None and line.entity != ALL_LIGHTS and (entity is None or not entity.answers)
            named = () if line.entity == ALL_LIGHTS else (Cell(line.entity, fixed=True),)
            cells.append([row["order"], IconRow(row["icon"].field, row["icon"].text, row["icon"].error,
                                                picture=icons.key_of(line.icon, icons.LOST if lost else state)), row["text"],
                          Cell(entity.name if entity else line.name, more=(*named, *self._hints(line, states))),
                          row.get("press") or rooms.WHEN_PRESSED[line.press],
                          Tick(part.remove, short(line.id), f"Remove {line.text}", short(line.id) in away)])
        full = len(cells) >= part.most
        left = ", ".join(line.text for line in self._left(part, one))
        waits = part is SCENES and not cells  # each of them only switches off
        return Table(part.names, columns=("Order", "Icon", TEXT.label, "Entity", PRESS.label, "Remove"), cells=cells,
                     empty=f"No {part.name.lower()} yet.", text=[
                         part.about, *([f"{part.most} lines at most."] if full else []),
                         *([f"Not on the phones before this list has a scene: {left}." if waits else
                            f"These ones have no place on the phones: {left}."] if left else [])],
                     button=None if full or not room.server else Button(f"Add {part.names}", action=part.key))

    @staticmethod
    def _left(part: Part, one: Filled) -> list[Line]:
        """The lines of a list that have no place on the phones."""
        return [line for line in one.left if (line.domain == "scene" or line.press == SWITCH_OFF) == (part is SCENES)]

    @staticmethod
    def _check_group(one: Filled, ticks: set[str]) -> Table:
        """What is in the room in Home Assistant, and not on the phones."""
        cells = [[Tick("check", short(check.line.id), f"Add {check.line.name}", short(check.line.id) in ticks) if check.may else "",
                  Cell(check.line.name, more=(Cell(check.line.entity, fixed=True),)), check.why]
                 for check in sorted(one.check, key=lambda check: not check.may)]
        return Table("To Check", columns=("Add", "Entity", "Why It Is Not on the Phones"), cells=cells, text=[TO_CHECK])

    @staticmethod
    def _hints(line: Line, states: States | None) -> list[Cell]:
        """Under the name of an entity: what is wrong with it now, or what it switches off."""
        if line.entity == ALL_LIGHTS:
            lights = [states[id].name if states and id in states else id for id in line.lights]
            return [Cell(f"Switches off: {_some(lights)}")]
        if states is None:
            return []
        entity = states.get(line.entity)
        if entity is None:
            return [Cell("Not in Home Assistant now", icon="warning")]
        if not entity.answers:
            return [Cell("Not available now", icon="warning")]
        if line.press == START and (why := unsafe(entity, states, line.agreed, line.controls)):
            return [Cell(f"The phones cannot start it: {why}", icon="warning")]
        if line.press == SWITCH_OFF and (lights := rooms.lights_of(entity, states)):
            return [Cell(f"Switches off: {_some(lights)}")]
        return []

    async def room(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        house, one = self._this_room(request)
        if one is None:
            return self._no_room(session, house, request)
        _system, states, problem = await self._house(one.room.server)
        return self._room_page(session, house, one, states, messages=[("warning", problem)] if problem else [])

    async def new_room(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        house = self._house_service(request)
        if house is None:
            return self._no_room(session, house, request)
        if len(house.every) >= rooms.MOST_ROOMS:
            session.flash.append(("error", MOST_ROOMS))
            return self._redirect(path_of(house.service.ref))
        model = house.get(str(request.query_params.get("copy") or ""))
        if model is None:
            return self._room_page(session, house, Filled(Room(), None), None)
        return self._room_page(session, house, self._copy_room(model), None, copy=model, messages=[
            ("info", f"This is a copy of “{model.room.name}”, with its scenes and its devices, without its name."
                     + (" It is filled by hand: Home Assistant does not change it." if model.follows else ""))])

    @staticmethod
    def _copy_room(one: Filled) -> Filled:
        return Filled(replace(one.room, key="", name="", area="", changes=rooms.Changes()), None)

    # ----- the writes -------------------------------------------------------------------------------------------------

    async def save_new_room(self, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}"
        session, form, refused = await self._posted(request, back=back)
        if refused is not None:
            return refused
        house = self._house_service(request)  # from here to the write, nothing else runs
        if house is None:
            return self._no_room(session, house, request)
        copy, one = None, Filled(Room(), None)
        if "copy" in form:
            copy = house.get(str(form.get("copy")))
            if copy is None:
                return self._room_page(session, house, one, None, 409, messages=[("error", COPIED_GONE)])
            one = self._copy_room(copy)
            if str(form.get("copied")) != self._seen(house, copy, ())[0]:  # its lines, and their texts, are those of now
                return self._room_page(session, house, one, None, 409, copy=copy, messages=[
                    ("error", texts.changed_meanwhile(f"“{copy.room.name}”", house.service.set_by))])
        if len(house.every) >= rooms.MOST_ROOMS:
            session.flash.append(("error", MOST_ROOMS))
            return self._redirect(back)
        area = self._area_field(house, one.room) if not copy and AREA.name in form else None
        server = [self._server_field()] if self._may_change_server(one.room) else []
        typed = forms.read([self._name_field(one, area), ICON, *server, *([area] if area else [])], form)
        if self._incomplete(one.room, typed, form):
            return self._refuse(400, "The form is not complete.")
        if form.get(AREA.name) and not area:  # somebody took the last one while the page was open
            typed.errors = {AREA.key: texts.not_valid(AREA.label, NO_LONGER)}
        filled_by = str(typed.values.get(AREA.key) or "")
        if filled_by:
            return self._add_area(session, house, one, typed, *filled_by.split(":", 1))
        if typed.values.get(NAME.key) == "":  # no room of Home Assistant gives it one
            typed.errors[NAME.key] = texts.required(NAME.label)
        self._check_name(house, one, typed)
        if typed.errors:
            return self._room_page(session, house, one, None, 400, typed=typed, copy=copy)
        typed.values.pop(AREA.key, None)
        room = self._on_its_server(replace(one.room, key=rooms.new_key(), **typed.values), one.room.server)
        self._write_rooms(session, house.service_with(new=[room]), f"added the room “{room.name}” to")
        session.flash.append(("info", texts.ADDED))
        return self._redirect(self._room_path(house.service, room))

    def _add_area(self, session: Session, house: Rooms, one: Filled, typed: forms.Typed, server: str, area: str) -> Response:
        """A room that Home Assistant fills: one that was removed comes back with its changes."""
        if typed.values.get(SERVER.key, server) != server and SERVER.key not in typed.errors:
            typed.errors[AREA.key] = texts.not_valid(AREA.label, OTHER_SERVER)
        typed.errors.pop(SERVER.key, None)  # the room says it
        kept = next((room for room in house.saved if (room.server, room.area) == (server, area) and room.hidden), None)
        room = replace(kept, hidden=False) if kept else Room(house.key_for(server, area), "", "", server, area=area)
        if room.name and typed.values.get(NAME.key) == "":  # it has its own one again: another room may have it now
            typed.values[NAME.key] = typed.texts[NAME.key] = room.name
        name, icon = typed.values.get(NAME.key, ""), typed.values.get(ICON.key, "")
        known = next(found.name for found in house.free_areas(server) if found.id == area)
        if name:
            room = replace(room, name="" if name == known else name)
        if icon != Room().icon:
            room = replace(room, icon=icon)
        self._check_name(house, one, typed)
        if typed.errors:
            return self._room_page(session, house, one, None, 400, typed=typed)
        self._write_rooms(session, house.service_with({kept.key: None} if kept else {}, new=[room]), f"added the room “{room.name or known}” to")
        session.flash.append(("info", texts.ADDED))
        return self._redirect(self._room_path(house.service, room))

    async def save_room(self, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}/rooms/{request.path_params['key']}"
        session, form, refused = await self._posted(request, back=back, max_fields=FORM_FIELDS)
        if refused is not None:
            return refused
        _house, known = self._this_room(request)
        # Before the last look at the room: from there to the write, nothing else runs.
        _system, states, _problem = await self._house(known.room.server if known else "")
        house, one = self._this_room(request)
        if one is None:
            return self._no_room(session, house, request)
        room, form = one.room, self._under_their_numbers(one, form)
        rows = {part.key: {short(line.id): (line, part.fields(n, line, one)) for n, line in enumerate(part.lines(room), start=1)} for part in PARTS}
        away = {**{part.key: ticked(form, part.remove) for part in PARTS}, "check": ticked(form, "check")}
        area = self._area_field(house, room) if AREA.name in form else None  # an area may be free only since the page was opened
        fields = [self._name_field(one, area), ICON, *([self._server_field()] if self._may_change_server(room) else []), *([area] if area else []),
                  *(field for lines in rows.values() for _line, row in lines.values() for field in row.values())]
        typed = forms.read(fields, form)
        as_said = self._follow_proposals(one, typed, form)
        saved, lines = self._seen(house, one, (key.split("-")[1] for key in form if key.endswith("-order")))
        was_saved, _dot, were_lines = str(form.get("digest")).partition(".")
        if was_saved != saved:
            return self._room_page(session, house, one, states, 409, messages=[
                ("error", texts.changed_meanwhile("This room", house.service.set_by))])
        if one.follows and (not one.area or were_lines != lines or not as_said):  # without its own message, NOT_READ is the page's
            return self._room_page(session, house, one, states, 409, typed=replace(typed, errors={}), away=away,
                                   messages=[("error", LIST_CHANGED)] if one.area else [])
        if self._incomplete(room, typed, form):
            return self._refuse(400, "The form is not complete.")
        for part in PARTS:  # what is wrong in a line that goes away does not matter
            for line in away[part.key] & rows[part.key].keys():
                for field in rows[part.key][line][1].values():
                    typed.errors.pop(field.key, None)
        self._check_name(house, one, typed)
        server = str(typed.values.get(SERVER.key) or room.server)
        filled_by = str(typed.values.get(AREA.key, room.area) or "") if one.follows or area else ""  # after this Save
        checked = [check for check in one.check if check.may and short(check.line.id) in away["check"]]
        if form.get(AREA.name) and not area:  # the server was unticked while the page was open
            typed.errors[AREA.key] = texts.not_valid(AREA.label, NO_LONGER)
        elif filled_by and server != room.server and not one.follows:
            typed.errors[AREA.key] = texts.not_valid(AREA.label, OTHER_SERVER)
        elif checked and (server, filled_by) != (room.server, room.area):
            typed.errors[AREA.key] = texts.not_valid(AREA.label, TICKS_FIRST)
        if typed.errors:
            return self._room_page(session, house, one, states, 400, typed=typed, away=away)
        now = replace(room, name=typed.values[NAME.key] or one.name, icon=typed.values[ICON.key], **{
            part.key: self._new_lines(part, one, rows[part.key], typed, away[part.key]) for part in PARTS})
        now = replace(now, scenes=rooms.lights_last(now.scenes))
        # The line for all the lights goes by itself with the last scene, in a room that Home Assistant fills.
        if now.scenes and now.scenes[0].press == SWITCH_OFF and not (
                now.scenes[0].entity == ALL_LIGHTS and filled_by and server == room.server):
            return self._room_page(session, house, one, states, 400, typed=typed, away=away, messages=[
                ("error", f"Update failed. {NEEDS_A_SCENE}")])
        new = self._changed_service(house, one, now, server, filled_by, checked)
        opens = next((part for part in PARTS if form.get("action") == part.key), None)
        if new is not None:
            self._write_rooms(session, new, f"changed the room “{now.name}” of")
            session.flash.append(("info", texts.UPDATED))
            if any(check.line.domain in SWITCHED and check.line.press == NOTHING for check in checked):
                session.flash.append(("info", NOTHING_YET))
        elif opens is None:
            session.flash.append(("info", texts.NO_CHANGE))
        return self._redirect(f"{back}/{opens.key}" if opens else back)

    def _changed_service(self, house: Rooms, one: Filled, now: Room, server: str, area: str, checked: Sequence[automatic.Check]) -> Service | None:
        """The service once a room of it is `now`, on this server, filled by this area ("": by hand). None: nothing changed."""
        before = one.room
        words = house.words.get(before.server, {})
        if server != before.server:  # its own one was deleted in Voice Apps
            by_hand = replace(now, server=server, area="", changes=rooms.Changes())
            return house.service_with({before.key: self._on_its_server(by_hand, before.server)}, new=[house.hide(before)] if one.follows else ())
        if not one.follows:
            if not area:
                return house.service_with({before.key: now}) if now != before else None
            reading = house.readings[server]
            saved, words = automatic.link(now, reading, reading.area(area), words, house.all_off)
            hidden = {room.key: None for room in house.saved if room.hidden and (room.server, room.area) == (server, area)}
            return house.service_with({before.key: saved, **hidden}, words=(server, words))
        saved, new_words = automatic.changes_of(one, now, words)
        if not area:  # what was removed stays away if Home Assistant fills it again
            by_hand = replace(now, area="", changes=rooms.Changes(removed=saved.changes.removed))
            return house.service_with({before.key: by_hand}, new=[house.hide(before)])
        for part in PARTS:
            if ids := [check.line.id for check in checked if check.part == part.key]:
                saved = automatic.bring(one, saved, part.key, ids)
        if area != before.area:
            # Its own changes stay with its lines; what belongs to the other room does not.
            hidden = {room.key: None for room in house.saved if room.hidden and (room.server, room.area) == (server, area)}
            saved = replace(saved, area=area, changes=rooms.Changes())
            return house.service_with({before.key: saved, **hidden}, new=[house.hide(before)], words=(server, new_words))
        if saved == one.saved and new_words == dict(words):
            return None
        return house.service_with({before.key: saved}, words=(server, new_words))

    @staticmethod
    def _incomplete(room: Room, typed: forms.Typed, form: Any) -> bool:
        """Did a part of the form not arrive? The server of a room with lines is a field only once it was deleted in Voice Apps: this may
        have happened while the page was open. The room then keeps it, and its page says so."""
        if room.scenes or room.devices or room.area:
            typed.absent.discard(SERVER.key)
        return bool(typed.absent) or WHOLE not in form

    @staticmethod
    def _on_its_server(room: Room, before: str) -> Room:
        """An administrator accepted a scene that does not say what it controls: this one, of the server `before`, and not the one that
        has the same name on another server."""
        if room.server == before:
            return room
        return replace(room, scenes=tuple(replace(line, agreed=False, key="") for line in room.scenes),
                       devices=tuple(replace(line, key="") for line in room.devices))

    @staticmethod
    def _new_lines(part: Part, one: Filled, rows: Mapping[str, tuple[Line, dict[str, Field]]], typed: forms.Typed,
                   away: set[str]) -> tuple[Line, ...]:
        kept = []
        for number, (name, (line, fields)) in enumerate(rows.items(), start=1):
            if name in away:
                continue
            values = {key: typed.values[field.key] for key, field in fields.items()}
            if not values["text"]:  # of a line that Home Assistant fills
                values["text"] = one.base[part.key][line.id].text
            kept.append((number, values.pop("order"), replace(line, **values)))
        return tuple(in_order(kept))

    @staticmethod
    def _check_name(house: Rooms, one: Filled, typed: forms.Typed) -> None:
        name = str(typed.values.get(NAME.key, "")).casefold()
        if name and any(other.room.name.casefold() == name for other in house.every if other.room.key != one.room.key):
            typed.errors[NAME.key] = texts.not_unique(NAME.label)

    def _write_rooms(self, session: Session, service: Service, what: str) -> None:
        self.state.store.save_service(service, session.userid)
        log.info("%s %s the service %d (%s)", session.userid, what, service.id, service.name)

    async def ask_delete_room(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        house, one = self._this_room(request)
        if one is None:
            return self._no_room(session, house, request)
        path, room, service = self._room_path(house.service, one.room), one.room, house.service
        return self.question(session, title=TITLE, question=texts.delete_one("Room"), button=DELETE, path=f"{path}/delete", back=path,
                             topic=TOPIC, related=self._back_to(service), legend="Room Information", facts=[
                                 Fact("Name", room.name), Fact("Service", service.name), Fact("Scenes", len(room.scenes)),
                                 Fact("Devices", len(room.devices))],
                             messages=[*(("warning", shows_it(other)) for other in self._shown_by(house, room)),
                                       *([("info", BACK_AGAIN)] if one.follows else [])])

    async def delete_room(self, request: Request) -> Response:
        back = f"{SERVICE.path}/{request.path_params['id']}"
        session, _form, refused = await self._posted(request, back=back)
        if refused is not None:
            return refused
        house, one = self._this_room(request)
        if one is None:
            return self._no_room(session, house, request)
        self._write_rooms(session, self._without(house, [one.room.key]), f"deleted the room “{one.room.name}” of")
        session.flash.append(("info", texts.DELETED))
        return self._redirect(back)

    @staticmethod
    def _without(house: Rooms, keys: Iterable[str], order: Sequence[str] | None = None) -> Service:
        """The service without these rooms. What was changed in those that Home Assistant fills is kept. `order`: of all of them."""
        found = {key: house.get(key) for key in keys}
        return house.service_with({key: replace(one.saved, hidden=True) if one.follows else None for key, one in found.items()}, order=order)

    # ----- Add Scenes, Add Devices ------------------------------------------------------------------------------------

    def _said_now(self, entity: Entity) -> str:
        """The column State Now."""
        if entity.id == ALL_LIGHTS:
            return ""
        if not entity.answers:
            return "not available"
        if entity.domain == "scene":
            return "never started" if entity.state == "unknown" else f"started {self.when(entity.state)}"
        return f"{entity.state} {entity.attributes.get('unit_of_measurement') or ''}".strip()

    def _offered(self, part: Part, one: Filled, states: States) -> list[Entity]:
        """What a list of a room does not have yet."""
        there = {line.entity for line in (*part.lines(one.room), *self._left(part, one))}
        found = [entity for entity in states.values() if entity.domain in part.domains and entity.id not in there]
        if ALL_LIGHTS not in there and any(line.entity == ALL_LIGHTS for line in one.base.get(part.key, {}).values()):  # it was removed
            found.append(Entity(ALL_LIGHTS, "", {"friendly_name": ALL_THE_LIGHTS}))
        return found

    async def _more_lines(self, part: Part, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        house, one = self._this_room(request)
        if one is None:
            return self._no_room(session, house, request)
        room, service = one.room, house.service
        _system, states, problem = await self._house(room.server)
        path = f"{self._room_path(service, room)}/{part.key}"
        listing = lists.listing(request.query_params, session.lists, f"add {part.key} {room.key}", path=path, search=("name", "id", "type"),
                                columns=(Column("name", "Name"), Column("id", "Entity ID"), Column("type", "Type"), Column("now", "State Now")))

        def kind(entity: Entity) -> str:
            return rooms.TYPES.get(entity.domain, "Lights")

        def named(entity: Entity) -> str:
            return "" if entity.id == ALL_LIGHTS else entity.id

        shown = listing.show(self._offered(part, one, states or {}), {"name": lambda e: e.name, "id": named, "type": kind, "now": self._said_now})
        rows = [ListRow([entity.name, named(entity), kind(entity), self._said_now(entity)], key=entity.id) for entity in shown]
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
        _house, known = self._this_room(request)
        system, states, problem = await self._house(known.room.server if known else "", now=True)
        house, one = self._this_room(request)  # from here to the write, nothing else runs
        if one is None:
            return self._no_room(session, house, request)
        room, service, again = one.room, house.service, f"{back}/{part.key}"
        if states is None or system is None or system.id != room.server or one.follows and not one.area:
            session.flash.append(("error", f"Add failed. {problem or (NOT_READ if one.follows else NO_SERVER)}"))
            return self._redirect(again)
        offered = {entity.id: entity for entity in self._offered(part, one, states)}
        chosen = [offered[id] for id in dict.fromkeys(lists.selected(form)) if id in offered]
        refusals = [("error", f"“{entity.name}” was not added: {why}.") for entity in chosen if entity.domain == "scene"
                    and (why := unsafe(entity, states, True))]
        chosen = [entity for entity in chosen if entity.domain != "scene" or not unsafe(entity, states, True)]
        if not chosen:
            session.flash += refusals or [("error", texts.none_selected(part.legend))]
            return self._redirect(again)
        unsure = [entity for entity in chosen if entity.domain == "scene" and not rooms.says_what(entity)]
        if unsure and form.get("action") != "yes":  # the button of the question
            return self.question(session, title=TITLE, question=UNKNOWN, button=Button("Add", "new"), path=again, back=again, topic=TOPIC,
                                 related=self._back_to(service), messages=refusals, hidden={"selected": [entity.id for entity in chosen]},
                                 groups=[Group("Scenes", grid=Grid(("Name", "Entity ID"), [(entity.name, entity.id) for entity in unsure]))])
        if len(part.lines(room)) + len(chosen) > part.most:
            session.flash.append(("error", f"Add failed. A room has {part.most} {part.names.lower()} at most."))
            return self._redirect(again)
        reading = house.readings.get(room.server)
        # What is in the room in Home Assistant comes back as it was, or is accepted; the rest is added by hand.
        own = {**{line.entity: line for line in one.base.get(part.key, {}).values()},
               **{check.line.entity: check.line for check in one.check if check.part == part.key and check.may}}
        called = replace(room, name=one.area.name) if one.area else room
        new = [own.get(entity.id) or replace(
            rooms.line_for(entity, called, scene=part is SCENES, all_off=house.all_off, agreed=entity in unsure),
            key=reading.by_id[entity.id].key if reading and entity.id in reading.by_id else "") for entity in chosen]
        lines = (*part.lines(room), *new)
        if part is SCENES and rooms.lights_last(lines)[0].press == SWITCH_OFF:
            session.flash.append(("error", f"Add failed. {NEEDS_A_SCENE}"))
            return self._redirect(again)
        if one.follows:
            saved = automatic.bring(one, one.saved, part.key, [line.id for line in new if line.entity in own],
                                    [line for line in new if line.entity not in own])
        else:
            saved = replace(room, **{part.key: rooms.lights_last(lines) if part is SCENES else lines})
        self._write_rooms(session, house.service_with({room.key: saved}),
                          f"added {', '.join(line.entity for line in new)} to the room “{room.name}” of")
        session.flash += [*refusals, ("info", texts.UPDATED)]
        if any(line.press == NOTHING and line.domain in SWITCHED for line in new):
            session.flash.append(("info", NOTHING_YET))
        return self._redirect(back)


def _some(names: Sequence[str]) -> str:
    more = len(names) - MEMBERS
    return f"{', '.join(names[:MEMBERS])}{f', and {more} more' if more > 0 else ''}"
