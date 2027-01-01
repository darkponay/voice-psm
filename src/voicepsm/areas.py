"""The rooms of a house as Home Assistant has them, which it calls areas: what is in each of them that a phone may show.

One reading has the areas, and every scene, light, switch, fan, toggle and sensor with the area that it is in. It is made once a
minute for the servers that fill rooms, kept in the database, and used as long as there is no newer one: when Home Assistant does not
answer, or starts again, nothing leaves the phones.

What is in an area is said by the registries of Home Assistant alone. The states only say what each thing is called and what it
controls; while a thing does not answer, what it was last is kept.

A thing is known by the number that the registry gave it, which stays when somebody changes its entity ID. What has no number (a
scene written by hand without an "id") has its entity ID in this place, and is in no area.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from typing import TYPE_CHECKING, Any

from voiceapps_client.systems import System, SystemProblem

from voicepsm.homeassistant import Registries
from voicepsm.rooms import SHOWN, STARTED, Entity, States, clean, domain_of

if TYPE_CHECKING:
    from voicepsm.server import State

log = logging.getLogger(__name__)

EVERY = 60.0  # seconds between two readings
# What is read: group is here for the scenes that control one. It is never a line.
READ = frozenset({*SHOWN, *STARTED, "group"})
# Of the attributes, what says what a thing is. Not how it is now: this changes all day.
LASTING = ("friendly_name", "entity_id", "group_entities", "name", "group_name", "device_class", "is_hue_group", "lights")


@dataclass(frozen=True)
class Area:
    id: str
    name: str
    sensors: Mapping[str, str] = field(default_factory=dict)  # "temperature", "humidity" -> the sensor that is chosen for it there


@dataclass(frozen=True)
class Thing:
    """An entity, with what lasts of it."""

    key: str  # its number in the registry; else its entity ID
    id: str  # its entity ID now
    area: str = ""  # "": none
    shown: bool = False  # False: hidden, a setting, a diagnostic, or not in the registry
    seen: bool = True  # False: it has not answered yet since it is there
    attributes: Mapping[str, Any] = field(default_factory=dict)

    @cached_property
    def entity(self) -> Entity:
        """As the functions of rooms.py want it, without a state."""
        return Entity(self.id, "", self.attributes)

    @property
    def domain(self) -> str:
        return domain_of(self.id)


@dataclass(frozen=True)
class Reading:
    """What a server had at one moment."""

    at: str = ""  # ISO, UTC
    areas: tuple[Area, ...] = ()
    things: tuple[Thing, ...] = ()  # in the order of the registry: the new ones are last

    def same(self, other: Reading | None) -> bool:
        return other is not None and dataclasses.replace(other, at=self.at) == self

    def area(self, id: str) -> Area | None:
        return next((area for area in self.areas if area.id == id), None)

    @cached_property
    def by_key(self) -> dict[str, Thing]:
        return {thing.key: thing for thing in self.things}

    @cached_property
    def by_id(self) -> dict[str, Thing]:
        return {thing.id: thing for thing in self.things}

    @cached_property
    def states(self) -> States:
        return {thing.id: thing.entity for thing in self.things}

    @cached_property
    def _in_areas(self) -> dict[str, list[Thing]]:
        found: dict[str, list[Thing]] = {}
        for thing in self.things:
            if thing.area and thing.shown and thing.seen:
                found.setdefault(thing.area, []).append(thing)
        return found

    def inside(self, area: str) -> list[Thing]:
        """What may be shown of an area."""
        return self._in_areas.get(area, [])

    @cached_property
    def _adopted(self) -> dict[str, str]:
        """The lights of no area that one group holds: they are where it is. A lamp that is only used in a group often has none."""
        places: dict[str, set[str]] = {}
        for thing in self.things:
            if thing.area and thing.domain == "light":
                for member in thing.entity.members or ():
                    places.setdefault(member, set()).add(thing.area)
        return {id: next(iter(areas)) for id, areas in places.items() if len(areas) == 1}

    def place(self, id: str) -> str:
        """The area of a thing that a scene or a group controls. "": none."""
        thing = self.by_id.get(id)
        return (thing.area if thing else "") or self._adopted.get(id, "")

    @cached_property
    def lights(self) -> dict[str, list[str]]:
        """The entity IDs of the lights of each area, the hidden ones too."""
        found: dict[str, list[str]] = {}
        for thing in self.things:
            if thing.domain == "light" and (area := self.place(thing.id)):
                found.setdefault(area, []).append(thing.id)
        return found

    @cached_property
    def wandering(self) -> list[Thing]:
        """The scenes that are in no area."""
        return [thing for thing in self.things if thing.domain == "scene" and not thing.area and thing.seen
                and (thing.shown or thing.key == thing.id)]

    def nowhere(self, domain: str) -> int:
        """How many scenes, or lights, are in no area, and so never come by themselves."""
        return sum(thing.domain == domain and not self.place(thing.id) and thing.seen for thing in self.things
                   if thing.shown or thing.key == thing.id)

    # ----- in the database --------------------------------------------------------------------------------------------

    def dump(self) -> dict[str, Any]:
        return {"at": self.at, "areas": [dataclasses.asdict(area) for area in self.areas],
                "things": [[t.key, t.id, t.area, t.shown, t.seen, dict(t.attributes)] for t in self.things]}

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> Reading:
        return cls(data["at"], tuple(Area(**area) for area in data["areas"]), tuple(Thing(*thing) for thing in data["things"]))


# ----- from what Home Assistant gives -----------------------------------------------------------------------------------


def read(house: Registries, before: Reading | None) -> Reading:
    """`before`: the last reading of this server. Raises KeyError, TypeError, AttributeError when it is not what Home Assistant
    gives."""
    areas = tuple(Area(str(one["area_id"]), clean(str(one["name"])) or str(one["area_id"]), {kind: one[f"{kind}_entity_id"] for kind in ("temperature", "humidity")
                                                              if one.get(f"{kind}_entity_id")}) for one in house.areas)
    known, devices = {area.id for area in areas}, {one["id"]: one for one in house.devices}
    last = before.by_key if before else {}
    things, registered = [], set()
    for one in house.entities:
        id = str(one["entity_id"])
        registered.add(id)
        if domain_of(id) not in READ or one.get("disabled_by"):
            continue
        area = one.get("area_id") or _area_of(devices, one.get("device_id"))
        key, state = str(one["id"]), house.states.get(id)
        answers = state is not None and state.answers and not state.attributes.get("restored")
        old = last.get(key)
        things.append(Thing(key, id, area if area in known else "", not one.get("hidden_by") and not one.get("entity_category"),
                            answers or bool(old and old.seen), _lasting(state) if answers else old.attributes if old else {}))
    for id, state in house.states.items():
        if domain_of(id) in READ and id not in registered:
            old = last.get(id)
            things.append(Thing(id, id, seen=state.answers or bool(old and old.seen),
                                attributes=_lasting(state) if state.answers or not old else old.attributes))
    return Reading(datetime.now(UTC).isoformat(timespec="seconds"), areas, tuple(things))


def _area_of(devices: Mapping[str, Mapping[str, Any]], device: str | None) -> str | None:
    """The area of a device; else the one of the device that it is a part of (Home Assistant 2026.9 and later)."""
    seen: set[str] = set()
    while device and device in devices and device not in seen:
        seen.add(device)
        if area := devices[device].get("area_id"):
            return area
        device = devices[device].get("parent_device_id")
    return None


def _lasting(entity: Entity) -> dict[str, Any]:
    found = {key: value for key, value in entity.attributes.items() if key in LASTING and value is not None}
    # Lists in an order of their own: Philips Hue gives sets, which come in another order each time.
    return {key: sorted(map(str, value)) if isinstance(value, list | tuple | set) else value for key, value in found.items()}


# ----- the readings of all the servers ----------------------------------------------------------------------------------


class Areas:
    """The last reading of each server, by its id in Voice Apps: it stays when the server has another name, another address or
    another token."""

    def __init__(self, state: State) -> None:
        self.state = state
        self.readings: dict[str, Reading] = {}
        self.problems: dict[str, str] = {}  # why the last reading of a server failed
        self._kept: dict[str, Reading] = {}  # as they are in the database

    def load(self, text: str) -> None:
        self._kept = {id: Reading.load(data) for id, data in json.loads(text).items()}
        self.readings = dict(self._kept)

    async def watch(self) -> None:
        """Until cancelled."""
        while True:
            try:
                await self.look()
            except Exception:  # the next minute is another one
                log.exception("the rooms of Home Assistant could not be read")
            await asyncio.sleep(EVERY)

    async def look(self) -> None:
        """Reads the servers that fill rooms."""
        wanted = await asyncio.to_thread(self.state.followed)
        for system in self.state.houses:
            if system.id not in wanted:
                self.state.house.no_rooms(system)
        await asyncio.gather(*(self._quietly(system) for system in self.state.houses if system.id in wanted))
        await self.save()

    async def save(self) -> None:
        """What changed since the last time goes to the database. Of a server that fills no room, nothing is kept there."""
        wanted = await asyncio.to_thread(self.state.followed)
        kept = {id: reading for id, reading in self.readings.items() if id in wanted}
        if kept.keys() != self._kept.keys() or any(not reading.same(self._kept[id]) for id, reading in kept.items()):
            await self.keep(kept)

    async def keep(self, readings: Mapping[str, Reading]) -> None:
        text = json.dumps({id: reading.dump() for id, reading in readings.items()}, ensure_ascii=False)
        await asyncio.to_thread(self.state.store.keep, "areas", text)
        self._kept = dict(readings)

    async def keep_times(self) -> None:
        """When the service stops: with the time of the last readings. Until now, only what was new was kept."""
        if self._kept:
            await self.keep({id: self.readings.get(id, kept) for id, kept in self._kept.items()})

    async def _quietly(self, system: System) -> None:
        try:
            await self.read(system)
        except SystemProblem:  # the log has it, and the page of the service shows it
            pass

    async def read(self, system: System, *, asked: bool = False) -> Reading:
        """Reads a server now. `asked`: by an administrator, who may have changed what it refused. Raises SystemProblem."""
        try:
            house = await self.state.house.registries(system, asked=asked)
            try:
                reading = await asyncio.to_thread(read, house, self.readings.get(system.id))
            except (KeyError, TypeError, AttributeError, ValueError) as what:
                problem = SystemProblem(f"“{system.name}” did not give its rooms as Home Assistant does.", sent=True)
                if self.problems.get(system.id) != str(problem):
                    log.warning("%s %r", problem, what)
                raise problem from None
        except SystemProblem as problem:
            self.problems[system.id] = str(problem)
            raise
        self.problems.pop(system.id, None)
        self.readings[system.id] = reading
        return reading
