"""The pages of a house on the phones: its rooms, the lines of a room, its scenes.

    GET /phone/service/<id>?name=SEP...                               the rooms
    GET /phone/service/<id>?name=SEP...&room=1a2b3c4d                 a room: "Scenes" first, then its devices
    GET /phone/service/<id>?name=SEP...&room=1a2b3c4d&show=scenes     its scenes
    ...&press=<key>                                                   the same list, after the press on one of its lines

A line that acts has a key, which is good once, and only in the last list that the phone received. A phone that asks twice for the same
address, or goes back to one, does not switch anything a second time: it receives the list. The address never names a thing of Home
Assistant.

After each page, the cursor of a phone is on the first line. Where this line acts, a second press that comes too soon is not obeyed.

The rooms are kept by the phone. The other lists are already expired, as they are true at one moment only; so the softkey "Back" of the
scenes asks for the room again, and the one of a room is the phone's own "Exit", which shows the rooms.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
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
    NOTHING,
    START,
    SWITCH_OFF,
    Entity,
    Line,
    Room,
    States,
    active,
    ordinary,
    room_of,
    rooms_of,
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
        rooms = rooms_of(service)
        room = room_of(service, asking.get("room", ""))
        if not rooms:
            return message(asked.words, "no_rooms", asked.said(service.name))
        if room is None:
            return self._rooms(asked, service, rooms)
        scenes = bool(room.scenes) and asking.get("show") == "scenes"
        of = (service.id, room.key, scenes)
        if press is None:
            return await self._list(asked, service, room, scenes, shown=not head)
        given = self._given.get(asked.phone.name)
        order = given.orders.get(press) if given and given.of == of else None
        line = next((one for one in (room.scenes if scenes else room.devices) if order and one.entity == order.line.entity), None)
        if order is None or line is None or line.press != order.line.press:
            log.info("%s pressed a line of a list that is no longer the last one: nothing was sent", asked.phone.name)
            return await self._list(asked, service, room, scenes, said="press_again")
        if order.answer is None:
            if order.first and time.monotonic() - given.at < TOO_SOON_SECONDS:
                log.info("%s pressed the first line too soon after its list: nothing was sent", asked.phone.name)
                return await self._list(asked, service, room, scenes, said="press_again", at=given.at)
            order.answer = asyncio.create_task(self._press(asked, service, room, scenes, line, order.wanted))
        return await asyncio.shield(order.answer)  # while it runs: the same one for a phone that asks twice, or that gave up

    # ----- a press ----------------------------------------------------------------------------------------------------

    async def _press(self, asked: Asked, service: Service, room: Room, scenes: bool, line: Line, wanted: str) -> Response:
        system = self._system(room)
        done = await self.state.house.press(system, line, wanted) if system else Done("no_server")
        log.info("%s, room “%s”: %s %s: %s", asked.phone.name, room.name, wanted, line.entity, done.what)
        said = asked.words["done" if done.what == icons.OFF and line.press == SWITCH_OFF else done.what]
        if done.what in WITH_NAME:
            said = _about(asked.said(line.text), asked.words["colon"], said, xml.LONGEST_TITLE)
        return self._answer(asked, service, room, scenes, done.states, said)

    # ----- the pages --------------------------------------------------------------------------------------------------

    def _rooms(self, asked: Asked, service: Service, rooms: Sequence[Room]) -> Response:
        words, model = asked.words, asked.model
        items = [Item(asked.said(room.name), asked.url(f"service/{service.id}", room=room.key)) for room in rooms]
        keys = [SoftKey(words["select"], "SoftKey:Select", FIRST),
                SoftKey(words["exit"], "SoftKey:Exit", SECOND if model.two_keys else LAST)]
        prompt = "" if model.one_line else words["choose_room"]
        return answer(self._menu(asked, asked.said(service.name), prompt, items, [icons.key_of(room.icon, "", model.icon_side)
                                                                               for room in rooms], keys))

    async def _list(self, asked: Asked, service: Service, room: Room, scenes: bool, *, said: str = "", at: float | None = None,
                    shown: bool = True) -> Response:
        """The lines of a room, as they are now. `said`: a word for the bottom of the page."""
        states, problem = await self._states(room)
        said = problem or said
        line = asked.words[said] if said else "" if asked.model.one_line else f"Home Assistant, {asked.hour(datetime.now(UTC))}"
        return self._answer(asked, service, room, scenes, states, line, at, shown=shown)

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

    def _answer(self, asked: Asked, service: Service, room: Room, scenes: bool, states: States | None, prompt: str,
                at: float | None = None, *, shown: bool = True) -> Response:
        """The page of a list. Its keys take the place of those that the phone had, if it is `shown` and if the phone did not ask for
        another list since: a slow answer comes when the phone shows something else. `at`: when the phone received the list before this
        one, if a press on the first line has to wait from then."""
        words, colon = asked.words, asked.words["colon"]
        path, here = f"service/{service.id}", {"room": room.key, **({"show": "scenes"} if scenes else {})}
        lines = self._scenes(asked, room, states) if scenes else self._devices(asked, room, states)
        if not lines:
            return message(words, "no_lines", asked.said(room.name), keys=[SoftKey(words["back"], "SoftKey:Exit", FIRST)])
        orders: dict[str, Order] = {}
        items = []
        for number, one in enumerate(lines):
            more = dict(here)
            if one.line is None:
                more["show"] = "scenes"
            elif one.wanted and shown:
                key = secrets.token_hex(6)
                orders[key], more["press"] = Order(one.line, one.wanted, number == 0), key
            mark = "" if asked.model.state_icons else MARKS.get(one.state, "")
            text = f"{mark}{one.text}"
            items.append(Item(_about(text, colon, one.value, xml.LONGEST_NAME) if one.value else text, asked.url(path, **more)))
        last = self._given.get(asked.phone.name)
        if shown and (last is None or last.number <= asked.number):
            self._given[asked.phone.name] = Given((service.id, room.key, scenes), time.monotonic() if at is None else at, asked.number,
                                                  orders)
        side = asked.model.icon_side
        drawn = [icons.key_of(one.icon, one.state, side) for one in lines]
        if len(set(drawn)) > xml.MAX_ICONS:
            drawn = [icons.key_of(one.plain_icon, one.state, side) for one in lines]
        back = asked.url(path, room=room.key) if scenes else "SoftKey:Exit"
        update, leave = (LAST, SECOND) if asked.model.two_keys else (SECOND, LAST)
        title = _about(asked.said(room.name), colon, words["scenes_of"], xml.LONGEST_TITLE) if scenes else asked.said(room.name)
        keys = [SoftKey(words["select"], "SoftKey:Select", FIRST), SoftKey(words["update"], asked.url(path, **here), update),
                SoftKey(words["back"], back, leave)]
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
