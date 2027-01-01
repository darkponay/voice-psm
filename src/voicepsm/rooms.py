"""The rooms of a house, as an administrator chose them for the phones: a service of the template "home-assistant" holds them.

A room has scenes and devices of one Home Assistant server; each of them is a line of the phones. They are kept in the fields of the
service, as JSON, so a copy of the service has them too.
"""

from __future__ import annotations

import dataclasses
import re
import secrets
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from voicepsm.phone.xml import MAX_RICH_ENTRIES
from voicepsm.store import Service

TEMPLATE = "home-assistant"  # its key in templates.TEMPLATES

# What a press on a line does.
START, SWITCH_OFF, SWITCH, NOTHING = "start", "off", "switch", ""
WHEN_PRESSED = {START: "Start", SWITCH_OFF: "Switch Off", SWITCH: "Switch On or Off", NOTHING: "Nothing"}

SWITCHED = ("light", "switch", "fan", "input_boolean")  # what a phone may switch, by itself or with a scene
SHOWN = (*SWITCHED, "sensor")  # what may be in the devices of a room
STARTED = ("scene", "light")  # what may be in its scenes: a light is only switched off there
TYPES = {"scene": "Scene", "light": "Light", "switch": "Switch", "fan": "Fan", "input_boolean": "Toggle", "sensor": "Sensor"}

LONGEST_TEXT = 40  # characters of a line on the phones
MOST_ROOMS = MAX_RICH_ENTRIES  # of a service
MOST_SCENES = MAX_RICH_ENTRIES  # of a room
MOST_DEVICES = MAX_RICH_ENTRIES - 1  # the first line of a room opens its scenes


@dataclass(frozen=True)
class Line:
    """A scene or a device of a room."""

    entity: str  # Home Assistant's: "light.living_room"
    name: str  # Home Assistant's too, when the line was added
    text: str  # on the phones
    icon: str  # a key of icons.SCENES or icons.DEVICES
    press: str = NOTHING
    agreed: bool = False  # a scene: Home Assistant does not say what it controls, and an administrator agreed to it

    @property
    def domain(self) -> str:
        return domain_of(self.entity)


@dataclass(frozen=True)
class Room:
    key: str = ""  # in its address: it never changes. "": a new one
    name: str = ""
    icon: str = "room"  # a key of icons.ROOMS
    server: str = ""  # the id of a connected system of Voice Apps
    scenes: tuple[Line, ...] = ()
    devices: tuple[Line, ...] = ()


@dataclass(frozen=True)
class Entity:
    """A thing of Home Assistant, as it is now."""

    id: str
    state: str
    attributes: Mapping[str, Any] = field(default_factory=dict)

    @property
    def domain(self) -> str:
        return domain_of(self.id)

    @property
    def name(self) -> str:
        return str(self.attributes.get("friendly_name") or self.id)

    @property
    def members(self) -> list[str] | None:
        """What it is made of: a group, a scene. None: it does not say."""
        found = self.attributes.get("entity_id")
        return [str(one) for one in found] if isinstance(found, list | tuple) else None

    @property
    def answers(self) -> bool:
        return self.state != "unavailable"


States = Mapping[str, Entity]  # by their ids


def domain_of(entity: str) -> str:
    return entity.partition(".")[0]


# ----- in a service ---------------------------------------------------------------------------------------------------


def rooms_of(service: Service) -> tuple[Room, ...]:
    return tuple(Room(**{**room, "scenes": tuple(Line(**line) for line in room["scenes"]),
                         "devices": tuple(Line(**line) for line in room["devices"])}) for room in service.fields.get("rooms", ()))


def with_rooms(service: Service, rooms: Iterable[Room]) -> Service:
    kept = [{**dataclasses.asdict(room), "scenes": [dataclasses.asdict(line) for line in room.scenes],
             "devices": [dataclasses.asdict(line) for line in room.devices]} for room in rooms]
    return dataclasses.replace(service, fields={**service.fields, "rooms": kept})


def room_of(service: Service, key: str) -> Room | None:
    return next((room for room in rooms_of(service) if room.key == key), None)


def new_key() -> str:
    return secrets.token_hex(4)


def lights_last(scenes: Iterable[Line]) -> tuple[Line, ...]:
    """The cursor of a phone goes back to the first line after each press: the one that switches everything off is never there."""
    return tuple(sorted(scenes, key=lambda line: line.press == SWITCH_OFF))


# ----- what a scene controls ------------------------------------------------------------------------------------------


def says_what(scene: Entity) -> bool:
    """Is it known what this scene controls? Philips Hue does not list its lamps, but has nothing else."""
    return scene.members is not None or "group_name" in scene.attributes


def outside(scene: Entity, states: States) -> list[str]:
    """What a scene controls, its groups opened, that a phone may not: a lock, an alarm, a shutter... A scene of Home Assistant may
    hold anything."""
    waiting, seen, found = list(scene.members or ()), set(), []
    while waiting:
        one = waiting.pop()
        if one in seen:
            continue
        seen.add(one)
        entity = states.get(one)
        members = entity.members if entity else None
        if domain_of(one) != "group" and domain_of(one) not in SWITCHED or domain_of(one) == "group" and members is None:
            found.append(one)
        waiting += members or ()
    return sorted(found)


def active(scene: Entity, states: States) -> bool | None:
    """Is it the scene that the room shows now? None: nobody knows. The state of a scene is only the time of its last start, and
    nothing takes it back when somebody changes a lamp. Philips Hue knows: a smart scene says it, and the bridge has one list for
    each room, a select whose state is the name of the scene."""
    said = scene.attributes.get("is_active")
    if isinstance(said, bool):
        return said
    group, name = scene.attributes.get("group_name"), scene.attributes.get("name")
    if not group or not name:
        return None
    names = [other.attributes.get("name") for other in states.values()
             if other.domain == "scene" and other.attributes.get("group_name") == group]
    if names.count(name) > 1:  # the list then gives them numbers
        return None
    found = [one for one in states.values() if one.domain == "select" and one.name.casefold().startswith(str(group).casefold())
             and isinstance(one.attributes.get("options"), list) and set(one.attributes["options"]) >= set(names)]
    if len(found) != 1 or not found[0].answers:
        return None
    return found[0].state == name


# ----- what is proposed for a new line --------------------------------------------------------------------------------

# Parts of words, without accents, in the languages of the phones. The first icon that has one of them is taken.
SCENE_WORDS = (
    ("off", ("eteind", "eteint", "extinction", "turn off", "all off", "ausschalten", "alles aus", "apag")),
    ("night", ("nuit", "night", "nacht", "noche", "sleep", "dormir", "dodo", "coucher")),
    ("morning", ("matin", "morning", "morgen", "manana", "reveil", "wake", "sunrise", "lever")),
    ("movie", ("film", "movie", "cinema", "kino", "cine", "tele", "tv")),
    ("reading", ("lecture", "lire", "reading", "read", "lesen", "leer", "lectura")),
    ("meal", ("repas", "diner", "dejeuner", "dinner", "meal", "essen", "cena", "comida")),
    ("party", ("fete", "party", "fiesta", "disco")),
    ("relax", ("relax", "detente", "calme", "entspann", "chill")),
    ("dimmed", ("tamis", "dim", "doux", "douce", "veilleuse", "gedimmt", "tenue", "suave")),
    ("bright", ("plein", "bright", "energ", "stimul", "dynam", "concentr", "konzentr", "lumineu", "hell", "max", "100", "brillante")))
LIGHT_WORDS = (
    ("ceiling", ("plafon", "ceiling", "suspension", "lustre", "decke", "techo", "pendant")),
    ("floor", ("lampadaire", "floor", "stehl", "de pie")),
    ("table", ("chevet", "bedside", "table", "nacht", "tisch", "mesa", "mesilla", "bureau", "desk")))
SWITCH_WORDS = (("tv", ("tele", "tv", "fernseh")), ("fan", ("ventil", "fan", "lufter")),
                ("outlet", ("prise", "outlet", "plug", "socket", "steckdose", "enchufe")))


def plain(text: str) -> str:
    """Without accents and without case."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


def _by_words(text: str, words: Iterable[tuple[str, tuple[str, ...]]], otherwise: str) -> str:
    text = plain(text)
    return next((icon for icon, parts in words if any(re.search(rf"(?<![a-z0-9]){re.escape(part)}", text) for part in parts)), otherwise)


def icon_for(entity: Entity, *, scene: bool) -> str:
    """The icon that a new line has until somebody chooses another one."""
    if scene:
        return "off" if entity.domain == "light" else _by_words(entity.name, SCENE_WORDS, "scene")
    if entity.domain == "light":
        return _by_words(entity.name, LIGHT_WORDS, "bulb")
    if entity.domain == "fan":
        return "fan"
    if entity.domain == "sensor":
        return "humidity" if entity.attributes.get("device_class") in ("humidity", "moisture") else "temperature"
    return _by_words(entity.name, SWITCH_WORDS, "outlet" if entity.attributes.get("device_class") == "outlet" else "switch")


def ordinary(line: Line) -> str:
    """The icon of its kind, when a page would have more different ones than a phone accepts: there are few of these."""
    if line.press in (START, SWITCH_OFF):
        return "off" if line.press == SWITCH_OFF else "scene"
    return {"light": "bulb", "sensor": "temperature"}.get(line.domain, "switch")


def text_for(entity: Entity, room: Room) -> str:
    """The text that a new line has: Philips Hue's own name of a scene; else its name, without the one of the room before it."""
    if entity.domain == "scene" and entity.attributes.get("name"):
        return str(entity.attributes["name"])
    name, start = entity.name, plain(room.name)
    if start and plain(name).startswith(start) and len(plain(name)) == len(name):  # the same places in both
        rest = name[len(start):]
        if rest[:1] in " -:_/,." and rest.strip(" -:_/,."):
            name = rest.strip(" -:_/,.")
            name = name[0].upper() + name[1:]
    return name


def line_for(entity: Entity, room: Room, *, scene: bool, all_off: str = "", agreed: bool = False) -> Line:
    """A new line. `all_off`: the words for a group of lights that is switched off, in the language of the phones."""
    if scene:
        press = START if entity.domain == "scene" else SWITCH_OFF
        text = all_off if press == SWITCH_OFF and group_of_lights(entity) else text_for(entity, room)
    else:  # a switch may open a gate, or cut a heater: somebody has to choose
        press, text = SWITCH if entity.domain == "light" else NOTHING, text_for(entity, room)
    return Line(entity.id, entity.name, text[:LONGEST_TEXT].rstrip(), icon_for(entity, scene=scene), press, agreed)


def group_of_lights(entity: Entity) -> bool:
    return entity.domain == "light" and bool(entity.members or entity.attributes.get("is_hue_group"))


def lights_of(entity: Entity, states: States) -> list[str]:
    """The names of the lamps of a group, for the administrator: Philips Hue gives the names, the others their ids."""
    if isinstance(entity.attributes.get("lights"), list):
        return sorted(str(name) for name in entity.attributes["lights"])
    return sorted(states[id].name if id in states else id for id in entity.members or ())
