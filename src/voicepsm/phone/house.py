"""The pages of a house on the phones: its rooms, the lines of a room, its scenes.

    GET /phone/service/<id>?name=SEP...                               the rooms
    GET /phone/service/<id>?name=SEP...&room=1a2b3c4d                 a room: "Scenes" first, then its devices
    GET /phone/service/<id>?name=SEP...&room=1a2b3c4d&show=scenes     its scenes
    ...&press=<key>                                                   the same list, after the press on one of its lines

A service of the template "home-assistant-room" shows one room of a house, and nothing else of it: the same addresses, without room=.
The room is the one that is chosen on the page of the service. What a phone asks for never changes it, as nothing but the number of the
service was checked before.

A line that acts has a key, which is good once, and only in the last list that the phone received. A phone that asks twice for the same
address, or goes back to one, does not switch anything a second time: it receives the list. The address never names a thing of Home
Assistant.

After each page, the cursor of a phone is on the first line. Where this line acts, a second press that comes too soon is not obeyed.

The rooms are kept by the phone. The other lists are already expired, as they are true at one moment only; so the softkey "Back" of the
scenes asks for the room again, and the one of a room is the phone's own "Exit", which shows the rooms. A room that has scenes and no
device is its list of scenes.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from voiceapps_client.systems import HOME_ASSISTANT, System, SystemProblem
from voiceapps_client.texts import when

from voicepsm import icons
from voicepsm.homeassistant import DOWN, REFUSALS, REFUSED, Done
from voicepsm.phone import xml
from voicepsm.phone.answers import FIRST, LAST, SECOND, Asked, answer, message
from voicepsm.phone.xml import Item, SoftKey
from voicepsm.rooms import (
    ALL_LIGHTS,
    NOTHING,
    ONE_ROOM,
    START,
    SWITCH_OFF,
    Entity,
    Line,
    Room,
    States,
    TEMPLATE,
    active,
    ordinary,
)
from voicepsm.store import Service

if TYPE_CHECKING:
    from voicepsm.server import State

log = logging.getLogger(__name__)

LIST_SECONDS = 5  # for Home Assistant to give the states of a list
TOO_SOON_SECONDS = 2  # after a list, for a press on its first line
MARKS = {icons.ON: "[x] ", icons.ACTIVE: "[x] ", icons.OFF: "[  ] ", icons.LOST: "[?] "}  # on the phones without icons
WITH_NAME = ("on", "off", "started", "maybe_started", "unsure", "in_part", "lost", "unsafe")  # the others speak of the whole server
LONGEST_VALUE = 40  # characters of what a sensor says
NUMBER = re.compile(r"-?[0-9]+(\.[0-9]+)?(e[+-]?[0-9]+)?", re.IGNORECASE)


@dataclass(frozen=True)
class Opened:
    """What a phone looks at."""

    service: Service
    room: Room
    scenes: bool  # the scenes of the room?
    alone: bool  # does the service show this room only?

    @property
    def of(self) -> tuple[int, str, bool]:
        return self.service.id, self.room.key, self.scenes

    def address(self, asked: Asked, scenes: bool, **more: str) -> str:
        """Of this room, or of its scenes."""
        return asked.url(f"service/{self.service.id}", **({} if self.alone else {"room": self.room.key}),
                         **({"show": "scenes"} if scenes else {}), **more)


@dataclass
class Order:
    """What a key is for."""

    line: Line
    wanted: str  # START, or the state that the phone asks for: the opposite of the one that it showed
    first: bool  # is it on the first line?
    answer: asyncio.Task[Response] | None = None  # once it is pressed


@dataclass(frozen=True)
class Given:
    """The last list that a phone received."""

    of: tuple[int, str, bool]  # the service, the room, its scenes?
    at: float  # time.monotonic()
    number: int  # of the request that it answers
    orders: dict[str, Order] = field(default_factory=dict)


@dataclass(frozen=True)
class Shown:
    """A line of a list, before its page is made."""

    text: str
    icon: str
    state: str  # one of icons.STATES
    plain_icon: str  # when the page would have too many different icons
    value: str = ""  # of a sensor: never cut
    line: Line | None = None  # None: the line that opens the scenes
    wanted: str = ""  # "": a press only shows the list again


class House:
    def __init__(self, state: State) -> None:
        self.state = state
        self._given: dict[str, Given] = {}  # by the names of the phones
        self._numbers = itertools.count(1)

    async def page(self, asked: Asked, service: Service, request: Request) -> Response:
        asked.number = next(self._numbers)
        asking, press = request.query_params, request.query_params.get("press")
        head = request.method == "HEAD"  # it shows nothing: no key is given, and nothing is done
        if head and press is not None:
            return PlainTextResponse("a press is a GET", 405, headers={"Allow": "GET"})
        if service.template == ONE_ROOM:
            house = asked.catalog.services.get(service.fields["house"])
            found = self.state.rooms(house, asked.words).get(service.fields["room"]) if house and house.template == TEMPLATE else None
            if found is None:
                log.info("%s asked for the service %d, whose room no longer exists", asked.phone.name, service.id)
                return message(asked.words, "gone")
            room = found.room
        else:
            rooms = self.state.rooms(service, asked.words).shown
            room = next((one for one in rooms if one.key == asking.get("room")), None)
            if not rooms:
                return message(asked.words, "no_rooms", asked.said(service.name))
            if room is None:
                return self._rooms(asked, service, rooms)
        opened = Opened(service, room, bool(room.scenes) and (asking.get("show") == "scenes" or not room.devices), service.template == ONE_ROOM)
        if press is None:
            return await self._list(asked, opened, shown=not head)
        given = self._given.get(asked.phone.name)
        order = given.orders.get(press) if given and given.of == opened.of else None
        line = next((one for one in (room.scenes if opened.scenes else room.devices) if order and one.id == order.line.id), None)
        if order is None or line is None or line.press != order.line.press:
            log.info("%s pressed a line of a list that is no longer the last one: nothing was sent", asked.phone.name)
            return await self._list(asked, opened, said="press_again")
        if order.answer is None:
            if order.first and time.monotonic() - given.at < TOO_SOON_SECONDS:
                log.info("%s pressed the first line too soon after its list: nothing was sent", asked.phone.name)
                return await self._list(asked, opened, said="press_again", at=given.at)
            order.answer = asyncio.create_task(self._press(asked, opened, line, order.wanted))
        return await asyncio.shield(order.answer)  # while it runs: the same one for a phone that asks twice, or that gave up

    # ----- a press ----------------------------------------------------------------------------------------------------

    async def _press(self, asked: Asked, opened: Opened, line: Line, wanted: str) -> Response:
        system = self._system(opened.room)
        done = await self.state.house.press(system, line, wanted) if system else Done("no_server")
        log.info("%s, room “%s”: %s %s: %s", asked.phone.name, opened.room.name, wanted, ", ".join(line.lights) or line.entity, done.what)
        said = asked.words["done" if done.what == icons.OFF and line.press == SWITCH_OFF else done.what]
        if done.what in WITH_NAME:
            said = _about(asked.said(line.text), asked.words["colon"], said, xml.LONGEST_TITLE)
        return self._answer(asked, opened, done.states, said)

    # ----- the pages --------------------------------------------------------------------------------------------------

    def _rooms(self, asked: Asked, service: Service, rooms: Sequence[Room]) -> Response:
        words, model = asked.words, asked.model
        items = [Item(asked.said(room.name), asked.url(f"service/{service.id}", room=room.key)) for room in rooms]
        keys = [SoftKey(words["select"], "SoftKey:Select", FIRST),
                SoftKey(words["exit"], "SoftKey:Exit", SECOND if model.two_keys else LAST)]
        prompt = "" if model.one_line else words["choose_room"]
        return answer(self._menu(asked, asked.said(service.name), prompt, items, [icons.key_of(room.icon, "", model.icon_side)
                                                                               for room in rooms], keys))

    async def _list(self, asked: Asked, opened: Opened, *, said: str = "", at: float | None = None, shown: bool = True) -> Response:
        """The lines of a room, as they are now. `said`: a word for the bottom of the page."""
        states, problem = await self._states(opened.room)
        said = problem or said
        line = asked.words[said] if said else "" if asked.model.one_line else f"Home Assistant, {asked.hour(datetime.now(UTC))}"
        return self._answer(asked, opened, states, line, at, shown=shown)

    async def _states(self, room: Room) -> tuple[States | None, str]:
        """And a word when there are none."""
        system = self._system(room)
        if system is None:
            return None, "no_server"
        try:
            return await self.state.house.states(system, LIST_SECONDS), ""
        except SystemProblem as problem:
            return None, REFUSED if problem.status in REFUSALS else DOWN

    def _system(self, room: Room) -> System | None:
        system = self.state.settings.system(room.server)
        return system if system and system.kind == HOME_ASSISTANT else None

    def _answer(self, asked: Asked, opened: Opened, states: States | None, prompt: str, at: float | None = None, *,
                shown: bool = True) -> Response:
        """The page of a list. Its keys take the place of those that the phone had, if it is `shown` and if the phone did not ask for
        another list since: a slow answer comes when the phone shows something else. `at`: when the phone received the list before this
        one, if a press on the first line has to wait from then."""
        words, colon = asked.words, asked.words["colon"]
        room, scenes = opened.room, opened.scenes
        lines = self._scenes(asked, room, states) if scenes else self._devices(asked, room, states)
        leave = SoftKey(words["exit" if opened.alone else "back"], "SoftKey:Exit", FIRST)
        if not lines:
            return message(words, "no_lines", asked.said(room.name), keys=[leave])
        orders: dict[str, Order] = {}
        items = []
        for number, one in enumerate(lines):
            address = opened.address(asked, scenes or one.line is None)
            if one.line and one.wanted and shown:
                key = secrets.token_hex(6)
                orders[key], address = Order(one.line, one.wanted, number == 0), opened.address(asked, scenes, press=key)
            mark = "" if asked.model.state_icons else MARKS.get(one.state, "")
            text = f"{mark}{one.text}"
            items.append(Item(_about(text, colon, one.value, xml.LONGEST_NAME) if one.value else text, address))
        last = self._given.get(asked.phone.name)
        if shown and (last is None or last.number <= asked.number):
            self._given[asked.phone.name] = Given(opened.of, time.monotonic() if at is None else at, asked.number, orders)
        side = asked.model.icon_side
        drawn = [icons.key_of(one.icon, one.state, side) for one in lines]
        if len(set(drawn)) > xml.MAX_ICONS:
            drawn = [icons.key_of(one.plain_icon, one.state, side) for one in lines]
        if scenes and room.devices:
            leave = SoftKey(words["back"], opened.address(asked, False), FIRST)
        update, last = (LAST, SECOND) if asked.model.two_keys else (SECOND, LAST)
        title = _about(asked.said(room.name), colon, words["scenes_of"], xml.LONGEST_TITLE) if scenes else asked.said(room.name)
        keys = [SoftKey(words["select"], "SoftKey:Select", FIRST), SoftKey(words["update"], opened.address(asked, scenes), update),
                replace(leave, position=last)]
        return answer(self._menu(asked, title, prompt, items, drawn, sorted(keys, key=lambda key: key.position)), kept=False)

    def _menu(self, asked: Asked, title: str, prompt: str, items: Sequence[Item], drawn: Sequence[str],
              keys: Sequence[SoftKey]) -> str:
        if not asked.model.state_icons:
            return xml.menu(title, prompt, items, keys)
        used = list(dict.fromkeys(drawn))
        rich = [Item(item.name, item.url, used.index(icon)) for item, icon in zip(items, drawn, strict=True)]
        return xml.icon_menu(title, prompt, rich, [f"{self.state.config.phone_base_url}/icon/{icon}" for icon in used], keys)

    # ----- the lines --------------------------------------------------------------------------------------------------

    def _devices(self, asked: Asked, room: Room, states: States | None) -> list[Shown]:
        shown = [Shown(asked.words["scenes"], "scene", "", "scene")] if room.scenes else []
        for line in room.devices:
            entity = (states or {}).get(line.entity)
            text = asked.said(line.text)
            if line.domain == "sensor":
                value = _value(entity, asked) if entity else ""
                shown.append(Shown(text, line.icon, "" if value else icons.LOST, ordinary(line), asked.said(value) or "?", line))
                continue
            state = entity.state if entity and entity.state in (icons.ON, icons.OFF) else icons.LOST
            other = {icons.ON: icons.OFF, icons.OFF: icons.ON}.get(state, "")
            shown.append(Shown(text, line.icon, state, ordinary(line), line=line, wanted="" if line.press == NOTHING else other))
        return shown

    def _scenes(self, asked: Asked, room: Room, states: States | None) -> list[Shown]:
        shown = []
        for line in room.scenes:
            entity = (states or {}).get(line.entity)
            if line.entity == ALL_LIGHTS:
                there = any(id in (states or {}) and states[id].answers for id in line.lights)
                shown.append(Shown(asked.said(line.text), line.icon, "" if there else icons.LOST, ordinary(line), line=line,
                                   wanted=icons.OFF if there else ""))
                continue
            if entity is None or not entity.answers:
                shown.append(Shown(asked.said(line.text), line.icon, icons.LOST, ordinary(line), line=line))
                continue
            state = ""
            if line.press == START and (now := active(entity, states)) is not None:
                # An icon has a check mark, or nothing; a text says both, so that the names stay under each other.
                state = icons.ACTIVE if now else "" if asked.model.state_icons else icons.OFF
            shown.append(Shown(asked.said(line.text), line.icon, state, ordinary(line), line=line,
                               wanted=icons.OFF if line.press == SWITCH_OFF else START))
        return shown


def _about(name: str, colon: str, what: str, longest: int) -> str:
    """"Lamp: on", where the name is cut, and never what is said of it."""
    end = f"{colon} {what}"
    return name[:max(0, longest - len(end))].rstrip() + end


def _value(entity: Entity, asked: Asked) -> str:
    """What a sensor measures, as a person writes it. "": nobody knows."""
    if entity.state in ("unavailable", "unknown", ""):
        return ""
    text, unit = entity.state, str(entity.attributes.get("unit_of_measurement") or "")
    if entity.attributes.get("device_class") == "timestamp":
        return " ".join(when(text, asked.zone).split()[:2])
    if NUMBER.fullmatch(text) and ("." in text or "e" in text.lower()):
        number = float(text)
        text = f"{number:.{1 if abs(number) >= 10 else 2}f}".rstrip("0").rstrip(".")
        text = ("0" if text == "-0" else text).replace(".", asked.words["decimal"])
    return f"{text} {unit}".rstrip()[:LONGEST_VALUE]
