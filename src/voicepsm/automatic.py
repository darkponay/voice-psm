"""The rooms that Home Assistant fills: what comes by itself in each of them, and what an administrator changed there.

Two things are kept apart, and put together each time that a room is needed (Rooms): the last reading of Home Assistant (areas.py), and
what was changed in PSM (rooms.Changes). So what changes in Home Assistant is on the phones at the next reading, and no change is lost.
Only what differs from what PSM proposes is a change: a text that is the same as Home Assistant's name follows it.

By itself, a room receives the scenes that control nothing but its own lights, its lights, its temperature and its humidity, and a line
that switches off all its lights. Everything else that is in the room waits for an administrator (Check), with the reason.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property

from voicepsm.areas import Area, Reading, Thing
from voicepsm.phone.xml import LONGEST_TITLE
from voicepsm.rooms import (
    ALL_LIGHTS,
    MOST_DEVICES,
    MOST_ROOMS,
    MOST_SCENES,
    START,
    SWITCH_OFF,
    SWITCHED,
    TYPES,
    Changes,
    Entity,
    Line,
    Room,
    controlled,
    domain_of,
    followed,
    group_of_lights,
    lights_last,
    line_for,
    new_key,
    outside,
    room_icon,
    rooms_of,
    says_what,
    with_rooms,
    words_of,
)
from voicepsm.store import Service

SCENES, DEVICES = "scenes", "devices"  # the two lists of a room, as Room names them
PARTS = (SCENES, DEVICES)
MOST = {SCENES: MOST_SCENES, DEVICES: MOST_DEVICES}
MEASURED = ("temperature", "humidity")  # the sensors that come by themselves
NEVER = {"cover": "a cover", "lock": "a lock", "alarm_control_panel": "an alarm", "media_player": "a media player", "climate": "a thermostat",
         "valve": "a valve", "siren": "a siren", "vacuum": "a vacuum cleaner", "humidifier": "a humidifier", "water_heater": "a water heater",
         "camera": "a camera", "lawn_mower": "a lawn mower"}
ALL_THE_LIGHTS = "All the lights of the room"  # in the place of the name of an entity


@dataclass(frozen=True)
class Check:
    """Something of a room that does not come by itself."""

    part: str  # where it would be
    line: Line
    why: str  # a sentence without its end
    may: bool  # False: the phones never have it
    controls: tuple[str, ...] = ()  # the keys of what it controls now


@dataclass(frozen=True)
class Filled:
    """A room, whole."""

    room: Room  # as the phones show it
    saved: Room | None  # as it is saved; None: nothing is, it comes from Home Assistant alone
    follows: bool = False  # does Home Assistant fill it?
    area: Area | None = None  # None, when it follows: Home Assistant was not read yet
    reading: Reading | None = None
    base: Mapping[str, Mapping[str, Line]] = field(default_factory=dict)  # for each list, the lines that PSM proposes, by their ids
    agreed: frozenset[str] = frozenset()  # of them, those that had to be checked
    check: tuple[Check, ...] = ()
    left: tuple[Line, ...] = ()  # the lines that have no place on the phones
    name: str = ""  # the one that it has until somebody changes it

    @property
    def to_check(self) -> int:
        return sum(check.may for check in self.check)

    @property
    def empty(self) -> bool:
        """Home Assistant has nothing for the phones in it: they do not show it."""
        return self.follows and not self.room.scenes and not self.room.devices


# ----- what comes by itself ---------------------------------------------------------------------------------------------


def _doubt(thing: Thing, reading: Reading, area: Area) -> tuple[str, bool]:
    """Why a scene or a group of lights does not come by itself in this area, and whether an administrator may add it; "" when it does."""
    entity, scene = thing.entity, thing.domain == "scene"
    if found := outside(entity, reading.states):
        what = dict.fromkeys(NEVER.get(domain_of(id), id if domain_of(id) == "group" else domain_of(id).replace("_", " ")) for id in found)
        return f"Controls {', '.join(what)}: PSM never starts it", False
    if scene and not says_what(entity):
        return "Home Assistant does not say what it controls", True
    parts = [id for id in controlled(entity, reading.states) if id in reading.by_id]  # a scene keeps the lamps that no longer exist
    if scene and entity.members is not None and not parts:
        return "Controls nothing now", True
    lights = [id for id in parts if domain_of(id) == "light"]
    places = {reading.place(id) for id in lights}
    others = [one.name for one in reading.areas if one.id in places and one.id != area.id]
    nowhere = [reading.by_id[id].entity.name for id in lights if not reading.place(id)]
    more = [reading.by_id[id].entity.name for id in parts if domain_of(id) != "light"]
    said = [*([f"the lights of {_and(others)}"] if others else []), *([f"{_and(nowhere)}, in no room"] if nowhere else []),
            *([_and(more)] if more else [])]
    return (f"{'Also controls' if area.id in places else 'Controls'} {'; '.join(said)}" if said else ""), True


def _and(names: Sequence[str]) -> str:
    names = [*names[:5], f"{len(names) - 5} more"] if len(names) > 6 else list(names)
    return f"{', '.join(names[:-1])} and {names[-1]}" if len(names) > 1 else names[0]


def _measures(reading: Reading, area: Area) -> list[Thing]:
    """The temperature and the humidity of an area: those that are chosen in Home Assistant, else the only one of its kind."""
    found = []
    for kind in MEASURED:
        chosen = reading.by_id.get(area.sensors.get(kind, ""))
        if chosen and chosen.seen:
            found.append(chosen)
            continue
        there = [one for one in reading.inside(area.id) if one.domain == "sensor" and one.attributes.get("device_class") == kind]
        if len(there) == 1:
            found += there
    return found


def propose(reading: Reading, area: Area, accepted: Iterable[str] = ()) -> tuple[dict[str, list[Line]], list[Check]]:
    """(the lines that come by themselves in this area, what waits for an administrator), in the order of Home Assistant. `accepted`:
    what an administrator accepted there."""
    room, lights = Room(name=area.name), tuple(reading.lights.get(area.id, ()))
    lines: dict[str, list[Line]] = {SCENES: [], DEVICES: []}
    check: list[Check] = []

    def add(part: str, thing: Thing, why: str = "", may: bool = True) -> None:
        line = line_for(thing.entity, room, scene=part == SCENES)
        scene = thing.domain == "scene"
        line = replace(line, key=thing.key, controls=lights if scene else None, agreed=scene and not says_what(thing.entity))
        if why:
            held = controlled(thing.entity, reading.states)
            check.append(Check(part, line, why, may, tuple(reading.by_id[id].key for id in held if id in reading.by_id)))
        else:
            lines[part].append(line)

    for thing in reading.inside(area.id):
        if thing.domain in ("scene", "light"):
            add(SCENES if thing.domain == "scene" else DEVICES, thing, *_doubt(thing, reading, area))
        elif thing.domain in SWITCHED:
            kind = TYPES[thing.domain].lower()
            add(DEVICES, thing, "A fan is not added by itself" if kind == "fan" else f"A {kind} may control anything")
    for thing in reading.wandering:
        held = [id for id in controlled(thing.entity, reading.states) if id in reading.by_id]
        here = [domain_of(id) == "light" and reading.place(id) == area.id for id in held]
        if any(here) and (all(here) or thing.key in accepted):  # one that was accepted stays as long as it has a light of the room
            why, may = _doubt(thing, reading, area)  # a lock or a shutter is never in a reading
            add(SCENES, thing, "In no room of Home Assistant, but all its lights are in this one" if may and all(here) else why, may)
    for thing in _measures(reading, area):
        add(DEVICES, thing)
    lines[DEVICES].sort(key=lambda line: _rank(line, reading))
    return lines, check


def _rank(line: Line, reading: Reading) -> int:
    """The kinds of the devices, in their order: the groups of lights, the lights, what is switched, what is measured."""
    if line.domain == "light":
        thing = reading.by_id.get(line.entity)
        return 0 if thing and group_of_lights(thing.entity) else 1
    return 3 if line.domain == "sensor" else 2


# ----- a whole room -----------------------------------------------------------------------------------------------------


def _resolved(line: Line, reading: Reading | None) -> Line:
    """Under the entity ID that it has now."""
    thing = reading.by_key.get(line.key) if reading and line.key else None
    return replace(line, entity=thing.id) if thing and thing.id != line.entity else line


def _by_hand(room: Room, reading: Reading | None) -> Room:
    """A room that is filled by hand, under the entity IDs of now. Its scenes may control all that a phone may, also once Home Assistant
    filled it."""
    scenes, devices = ([_resolved(line, reading) for line in lines] for lines in (room.scenes, room.devices))
    now = {line.entity: found.entity for line, found in zip((*room.scenes, *room.devices), (*scenes, *devices), strict=True)}
    return replace(room, devices=tuple(devices), scenes=tuple(
        replace(line, controls=None, lights=tuple(now.get(id, id) for id in line.lights)) for line in scenes))


def _known(line: Line, reading: Reading) -> Line:
    """One that was added by hand, as Home Assistant names it now. It may control all that a phone may."""
    thing = reading.by_key.get(line.key) or reading.by_id.get(line.entity)
    return replace(line, controls=None, **({"key": thing.key, "entity": thing.id} if thing else {}))


def _by_default(part: str, lines: Iterable[Line], reading: Reading) -> list[Line]:
    return list(lights_last(lines)) if part == SCENES else sorted(lines, key=lambda line: _rank(line, reading))


def _in_order(part: str, lines: Sequence[Line], order: Sequence[str], reading: Reading) -> list[Line]:
    """As an administrator ordered them. What is new since goes to the end of its kind, or after the kinds that come before."""
    if not order:
        return _by_default(part, lines, reading)
    places = {id: number for number, id in enumerate(order)}
    out = sorted((line for line in lines if line.id in places), key=lambda line: places[line.id])
    for line in lines:
        if line.id not in places:
            rank = _rank(line, reading)
            out.insert(next((n + 1 for n in reversed(range(len(out))) if _rank(out[n], reading) <= rank), len(out)), line)
    return out


def fill(saved: Room, reading: Reading, area: Area, words: Mapping[str, Mapping[str, str]], all_off: str) -> Filled:
    """The room of an area, with what an administrator changed. `words`: of its server. `all_off`: the words of the line that switches
    everything off."""
    changes = saved.changes
    lines, waiting = propose(reading, area, changes.accepted)
    base = {part: {line.id: line for line in lines[part]} for part in PARTS}
    added = {part: [_known(line, reading) for line in getattr(saved, part) if line.entity != ALL_LIGHTS] for part in PARTS}
    check, accepted = [], set()
    own = {reading.by_id[id].key for id in reading.lights.get(area.id, ())}
    for one in waiting:
        agreed = changes.accepted.get(one.line.id)
        if one.may and agreed is not None and set(one.controls) <= {*agreed, *own}:
            held = tuple(thing.id for key in dict.fromkeys((*own, *agreed)) if (thing := reading.by_key.get(key)))
            base[one.part][one.line.id] = replace(one.line, controls=held if one.part == SCENES else None)
            accepted.add(one.line.id)
        elif one.line.id not in changes.removed and all(line.id != one.line.id for line in added[one.part]):
            check.append(one)
    whole: dict[str, list[Line]] = {}
    for part in PARTS:
        by_hand = {line.id for line in added[part]}
        found = [*(line for id, line in base[part].items() if id not in changes.removed and id not in by_hand), *added[part]]
        whole[part] = _in_order(part, [_changed(line, changes, words) if line.id not in by_hand else line for line in found],
                                changes.order.get(part, ()), reading)
    if off := _all_off(whole[SCENES], base, check, changes, reading, area, all_off):
        base[SCENES][off.id] = off
        if off.id not in changes.removed:
            whole[SCENES].append(_changed(off, changes, words))
    whole[SCENES], left = list(lights_last(whole[SCENES])), []
    if all(line.press != START for line in whole[SCENES]):  # what only switches off is never on line 1: it waits for a scene
        whole[SCENES], left = [], whole[SCENES]
    for part in PARTS:
        # What switches off, and what is measured, has its place.
        first = [line for line in whole[part] if line.press == SWITCH_OFF or line.domain == "sensor" and line.id in base[part]]
        others = [line for line in whole[part] if line not in first]
        kept = {line.id for line in [*first, *others][:MOST[part]]}
        left += [line for line in whole[part] if line.id not in kept]
        whole[part] = [line for line in whole[part] if line.id in kept]
    room = replace(saved, name=saved.name or area.name, icon=saved.icon or room_icon(area.name), scenes=tuple(whole[SCENES]),
                   devices=tuple(whole[DEVICES]))
    return Filled(room, saved, True, area, reading, base, frozenset(accepted), tuple(check), tuple(left), area.name)


def _changed(line: Line, changes: Changes, words: Mapping[str, Mapping[str, str]]) -> Line:
    press = changes.press.get(line.id, line.press) if line.domain in SWITCHED else line.press
    return replace(line, press=press, **words.get(line.id, {}))


def _all_off(scenes: Sequence[Line], base: Mapping[str, Mapping[str, Line]], check: Sequence[Check], changes: Changes, reading: Reading,
             area: Area, text: str) -> Line | None:
    """The line that switches off the lights of the room, all with one order. None: a line of the room does it already; or there is no
    scene, and it would be alone on line 1."""
    if all(line.press != START for line in scenes) or any(
            line.press == SWITCH_OFF or line.icon == "off" or line.id in base[SCENES] and base[SCENES][line.id].icon == "off" for line in scenes):
        return None
    away = {*changes.removed, *(one.line.id for one in check)}  # a group that also controls another room is one of them
    out = {thing.id for key in away if (thing := reading.by_key.get(key))}
    there = {thing.id: thing for thing in reading.inside(area.id) if thing.domain == "light" and thing.key not in away}
    closed = {**reading.states, **{id: Entity(id, "") for id in out}}  # what is away is not opened: its name is looked for
    groups = {id: held for id, thing in there.items() if (held := controlled(thing.entity, closed))}
    # Of a group that holds a lamp of another room, or one that is away: each of its lamps that are in this room.
    whole = {id for id, held in groups.items() if not out & set(held)
             and all(reading.place(one) == area.id for one in held if one in reading.by_id)}
    inside = {id for one in whole for id in groups[one]}
    lights = [id for id in there if id not in inside and (id in whole or id not in groups)]
    lights += [id for one in groups if one not in whole for id in groups[one]
               if id not in (*lights, *inside, *out) and reading.place(id) == area.id]
    if not lights:
        return None
    return Line(ALL_LIGHTS, ALL_THE_LIGHTS, text, "off", SWITCH_OFF, key=f"{ALL_LIGHTS}:{area.id}", lights=tuple(dict.fromkeys(lights)))


# ----- the changes ------------------------------------------------------------------------------------------------------


def changes_of(filled: Filled, after: Room, words: Mapping[str, Mapping[str, str]]) -> tuple[Room, dict[str, Mapping[str, str]]]:
    """What is saved of a room when an administrator wants it to be `after`: (the room, the words of its server). Of a room that Home
    Assistant fills, only the differences."""
    if not filled.follows:
        return after, dict(words)
    assert filled.area and filled.saved and filled.reading
    was, own = filled.saved.changes, dict(words)
    removed, accepted = list(was.removed), dict(was.accepted)
    press, order, added = dict(was.press), {}, {}
    for part in PARTS:
        base, now = filled.base[part], getattr(after, part)
        before = {line.id: line for line in getattr(filled.room, part)}
        by_hand = [_known(line, filled.reading) for line in getattr(filled.saved, part)]
        mine, ids = {line.id for line in by_hand}, [line.id for line in now]
        for id in before:
            if id in ids or id not in base:  # what was added by hand leaves this list, and nothing else
                continue
            accepted.pop(id, None)
            press.pop(id, None)
            if id not in filled.agreed and id not in removed:  # what was agreed to waits again
                removed.append(id)
        for line in now:
            proposed, old = base.get(line.id), before.get(line.id)
            if proposed is None:
                continue
            if line.id in removed:
                removed.remove(line.id)
            # Another room may show the same thing, and propose another text for it: what nobody touched here stays as it is.
            if old is None or line.id in mine or (line.text, line.icon) != (old.text, old.icon):
                own[line.id] = {key: getattr(line, key) for key in ("text", "icon") if getattr(line, key) != getattr(proposed, key)}
            press.pop(line.id, None)
            if line.press != proposed.press:
                press[line.id] = line.press
        here = [line for line in now if line.id not in base]
        # Those that had no place on the phones were not on the page: nobody took them away.
        added[part] = (*here, *(line for line in by_hand if line.id not in base and line.id not in before and line.entity != ALL_LIGHTS))
        plain = [line.id for line in _by_default(part, [*(line for line in base.values() if line.id in ids), *here], filled.reading)]
        kept = was.order.get(part, ())
        if ids == list(before):  # it may place something that is away for a while
            if kept and (ids != plain or not set(kept) <= set(ids)):
                order[part] = kept
            continue
        placed = list(ids)
        for number, id in enumerate(kept):  # what is away keeps its place, after the line that it followed
            if id not in before and id not in placed:
                placed.insert(next((placed.index(one) + 1 for one in reversed(kept[:number]) if one in placed), 0), id)
        if ids != plain or placed != ids:
            order[part] = tuple(placed)
    saved = replace(after, name="" if after.name == filled.name else after.name,
                    icon="" if after.icon == room_icon(filled.area.name) else after.icon, **added, changes=Changes(
                        was.called, tuple(removed), {id: value for id, value in press.items() if id not in removed}, accepted, order))
    return saved, {id: changed for id, changed in own.items() if changed}


def bring(filled: Filled, saved: Room, part: str, ids: Iterable[str], lines: Iterable[Line] = ()) -> Room:
    """What is saved of a room that Home Assistant fills, `saved` until now, once an administrator added something to one of its lists:
    `ids`, what is in the room, was removed or had to be checked; `lines`, what is not."""
    was, ids = saved.changes, set(ids)
    found = {one.line.id: one.controls for one in filled.check if one.may and one.line.id in ids}
    return replace(saved, **{part: (*getattr(saved, part), *lines)}, changes=replace(
        was, accepted={**was.accepted, **found},
        removed=tuple(id for id in was.removed if id not in ids)))


def link(saved: Room, reading: Reading, area: Area, words: Mapping[str, Mapping[str, str]],
         all_off: str) -> tuple[Room, dict[str, Mapping[str, str]]]:
    """A room that was filled by hand, filled by Home Assistant from now on: it keeps its lines, and receives the others."""
    off = f"{ALL_LIGHTS}:{area.id}"  # a room that Home Assistant filled once has this line
    lines = {part: tuple(replace(line, key=off) if line.entity == ALL_LIGHTS else _known(line, reading) for line in getattr(saved, part))
             for part in PARTS}
    given = {**words, **{line.id: {"text": line.text, "icon": line.icon} for line in lines[SCENES] if line.id == off}}
    # A light that the scenes switch off may still be one that was removed from the devices.
    ids = {line.id for part in PARTS for line in lines[part] if part == DEVICES or line.domain == "scene"}
    start = replace(saved, area=area.id, hidden=False, **lines, changes=Changes(
        removed=tuple(id for id in saved.changes.removed if id not in ids),
        order={part: tuple(line.id for line in lines[part]) for part in PARTS if lines[part]}))
    filled = fill(start, reading, area, given, all_off)
    return changes_of(filled, filled.room, words)


def unlink(filled: Filled) -> Room:
    """A room that Home Assistant filled, filled by hand from now on: as it is now."""
    return replace(filled.room, changes=Changes(removed=filled.saved.changes.removed if filled.saved else ()))


# ----- all the rooms of a house -----------------------------------------------------------------------------------------


def key_of(server: str, area: str) -> str:
    """The key of the room of an area: always the same one, before anything is saved of it."""
    return hashlib.sha256(f"{server} {area}".encode()).hexdigest()[:8]


class Rooms:
    """The rooms of a house, whole: the phones and the pages have no other source."""

    def __init__(self, service: Service, readings: Mapping[str, Reading], servers: Mapping[str, str], all_off: str) -> None:
        """`servers`: their names, by their ids. `all_off`: in the language of the phones."""
        self.service, self.readings, self.servers, self.all_off = service, readings, servers, all_off
        self.saved, self.automatic, self.words = rooms_of(service), followed(service), words_of(service)

    def follows(self, room: Room) -> bool:
        return bool(room.area) and not room.hidden and room.server in self.automatic

    @cached_property
    def every(self) -> tuple[Filled, ...]:
        """Those that are saved, in their order, then those that are new in Home Assistant."""
        out: list[Filled] = []
        for room in self.saved:
            reading = self.readings.get(room.server)
            if room.hidden:
                continue
            if not self.follows(room):
                out.append(Filled(_by_hand(room, reading), room, name=room.name))
            elif reading is None:
                out.append(Filled(replace(room, name=room.name or room.changes.called, icon=room.icon or "room"), room, True))
            elif area := reading.area(room.area):
                out.append(fill(room, reading, area, self.words.get(room.server, {}), self.all_off))
        known = {(room.server, room.area) for room in self.saved if room.area}
        keys = {room.key for room in self.saved}
        for server in self.automatic:
            for area in self.readings[server].areas if server in self.readings else ():
                if (server, area.id) not in known:
                    names = (area.id, *(f"{area.id} {number}" for number in range(2, len(keys) + 2)))
                    new = Room(next(key for name in names if (key := key_of(server, name)) not in keys), "", "", server, area=area.id)
                    out.append(fill(new, self.readings[server], area, self.words.get(server, {}), self.all_off))
        return self._named(out)

    def _named(self, rooms: Sequence[Filled]) -> tuple[Filled, ...]:
        """No two rooms have the same name: the one whose name is Home Assistant's takes the name of its server too."""
        taken = {one.room.name.casefold() for one in rooms if not one.follows or one.saved and one.saved.name}
        out = []
        for one in rooms:
            if one.follows:
                name = one.area.name if one.area else one.room.name
                server = self.servers.get(one.room.server)  # None: it was deleted in Voice Apps
                name, tries = name[:LONGEST_TITLE].rstrip(), [*([f" ({server[:16]})"] if server else []), *(f" ({n})" for n in range(2, 99))]
                chosen = next((text for text in (name, *(f"{name[:LONGEST_TITLE - len(end)].rstrip()}{end}" for end in tries))
                               if text.casefold() not in taken), name)
                mine = one.saved.name if one.saved else ""
                if not mine:
                    taken.add(chosen.casefold())
                one = replace(one, name=chosen, room=replace(one.room, name=mine or chosen))
            out.append(one)
        return tuple(out)

    @cached_property
    def shown(self) -> tuple[Room, ...]:
        """On the phones."""
        return tuple(one.room for one in self.every if not one.empty)[:MOST_ROOMS]

    @property
    def left(self) -> tuple[Room, ...]:
        """Those that have no place on the phones."""
        return tuple(one.room for one in self.every if not one.empty)[MOST_ROOMS:]

    @property
    def gone(self) -> tuple[Room, ...]:
        """Those that Home Assistant no longer has: what was changed in them is kept."""
        return tuple(room for room in self.saved if self.follows(room) and (reading := self.readings.get(room.server))
                     and not reading.area(room.area))

    def get(self, key: str) -> Filled | None:
        return next((one for one in self.every if one.room.key == key), None)

    def free_areas(self, server: str, room: Room | None = None) -> list[Area]:
        """The areas of a server that no other room has."""
        reading = self.readings.get(server)
        used = {one.room.area for one in self.every if one.follows and one.room.server == server and (not room or one.room.key != room.key)}
        return [area for area in reading.areas if area.id not in used] if reading and server in self.automatic else []

    # ----- the service with something new in it -----------------------------------------------------------------------

    def service_with(self, rooms: Mapping[str, Room | None] | None = None, *, order: Sequence[str] | None = None, new: Iterable[Room] = (),
                     words: tuple[str, Mapping[str, Mapping[str, str]]] | None = None, automatic: Iterable[str] | None = None) -> Service:
        """`rooms`: by their keys, those that change, None for one that is deleted. `order`: the keys of all the rooms of `every`. `new`: at
        the end. `words`: (the id of a server, all its words). Every room is saved from then on, so that none changes its place."""
        rooms, every = rooms or {}, {one.room.key: one.saved for one in self.every}
        keys = order or list(every)
        found = [rooms[key] if key in rooms else every[key] for key in keys]
        found += [rooms.get(room.key, room) for room in self.saved if room.key not in every]  # hidden, or gone in Home Assistant
        return with_rooms(self.service, [self._named_now(room) for room in (*found, *new) if room], automatic=automatic,
                          words=None if words is None else {**self.words, words[0]: words[1]})

    def _named_now(self, room: Room) -> Room:
        """With the name that its area has now: it is all that is known of it once Home Assistant deletes it."""
        reading = self.readings.get(room.server) if room.area else None
        area = reading.area(room.area) if reading else None
        return replace(room, changes=replace(room.changes, called=area.name)) if area else room

    def key_for(self, server: str, area: str) -> str:
        """The key of a room that is made for an area: the one that it has before anything is saved of it, if no other room has it."""
        key = key_of(server, area)
        return new_key() if key in {*(room.key for room in self.saved), *(one.room.key for one in self.every)} else key

    def hide(self, room: Room) -> Room:
        """The area of a room, without the room: it does not come back by itself."""
        return Room(self.key_for(room.server, room.area), "", "", room.server, area=room.area, hidden=True)

    def unfollow(self, server: str) -> Service:
        """The rooms of this server stay as they are, and no longer change with it. The phones do not show those that are empty, or that
        Home Assistant no longer has: they go, and what was changed in them is kept."""
        def away(room: Room | None) -> Room | None:
            changed = room and (room.name or room.icon or room.scenes or room.devices or replace(room.changes, called="") != Changes())
            return replace(room, hidden=True) if changed else None

        frozen = {room.key: away(room) for room in self.gone if room.server == server}
        for one in self.every:
            if one.room.server == server and (one.area or not one.follows):  # those that are filled by hand: with the entity IDs of now
                frozen[one.room.key] = one.room if not one.follows else away(one.saved) if one.empty else unlink(one)
        return self.service_with(frozen, automatic=[one for one in self.automatic if one != server])

    def namesake(self, server: str, area: Area) -> Filled | None:
        """The room that was filled by hand for an area: it was linked to it before, or it has its name."""
        by_hand = [one for one in self.every if not one.follows and one.room.server == server]
        return next((one for one in by_hand if one.room.area == area.id), None) or next(
            (one for one in by_hand if not one.room.area and one.room.name.casefold() == area.name.casefold()), None)

    def follow(self, server: str, ticked: Iterable[str]) -> Service:
        """Home Assistant fills the rooms of this server from now on: those whose areas are ticked, and the ones that it will make later.
        A room that was filled by hand is linked to its area when it is ticked."""
        reading, ticked = self.readings[server], set(ticked)
        words: Mapping[str, Mapping[str, str]] = self.words.get(server, {})
        rooms: dict[str, Room | None] = {}
        new = []
        hidden = {room.area: room for room in self.saved if room.server == server and room.area and room.hidden}
        names = {one.room.name.casefold() for one in self.every}
        for room in self.saved:
            if room.server == server and room.area and not room.hidden and not reading.area(room.area):  # deleted since
                rooms[room.key] = replace(room, area="", changes=Changes())
        for area in reading.areas:
            hand, kept = self.namesake(server, area), hidden.get(area.id)
            if area.id in ticked:
                if hand:
                    assert hand.saved
                    rooms[hand.room.key], words = link(hand.saved, reading, area, words, self.all_off)
                    if kept:
                        rooms[kept.key] = None
                elif kept:
                    rooms[kept.key] = None
                    new.append(replace(kept, hidden=False, name="" if kept.name.casefold() in names else kept.name))  # another has it now
                    names.add(kept.name.casefold())
                else:
                    new.append(Room(self.key_for(server, area.id), "", "", server, area=area.id))
                continue
            if hand and hand.saved and hand.saved.area:  # it was linked once, and is not any more
                rooms[hand.room.key] = replace(hand.saved, area="", changes=Changes())
            if not kept:
                new.append(self.hide(Room(server=server, area=area.id)))
        return self.service_with(rooms, new=new, words=(server, words), automatic=[*self.automatic, server])
