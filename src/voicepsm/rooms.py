"""The rooms of a house for the phones: a service of the template "home-assistant" holds them.

A room has scenes and devices of one Home Assistant server; each of them is a line of the phones. They are kept in the fields of the
service, as JSON, so a copy of the service has them too.

A room is filled by hand, or by Home Assistant. What is saved of the second kind is only what an administrator changed in it:
automatic.py makes the whole room of it, each time that one is needed.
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
ONE_ROOM = "home-assistant-room"  # the template of a service that shows one room of a house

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

ALL_LIGHTS = "all-lights"  # in the place of an entity: the line that switches off the lights of a room that Home Assistant fills


@dataclass(frozen=True)
class Line:
    """A scene or a device of a room."""

    entity: str  # Home Assistant's: "light.living_room"
    name: str  # Home Assistant's too, when the line was added
    text: str  # on the phones
    icon: str  # a key of icons.SCENES or icons.DEVICES
    press: str = NOTHING
    agreed: bool = False  # a scene: Home Assistant does not say what it controls, and an administrator agreed to it
    key: str = ""  # its number in the registry of Home Assistant, which stays when the entity ID changes. "": not known
    controls: tuple[str, ...] | None = None  # a scene: the only things that it may control when a phone starts it. None: no such limit
    lights: tuple[str, ...] = ()  # of ALL_LIGHTS: what it switches off

    @property
    def domain(self) -> str:
        return domain_of(self.entity)

    @property
    def id(self) -> str:
        """What names it in its room."""
        return self.key or self.entity


@dataclass(frozen=True)
class Changes:
    """What an administrator changed in a room that Home Assistant fills. The lines are named by Line.id."""

    called: str = ""  # the name that Home Assistant gave to the room then
    removed: tuple[str, ...] = ()
    press: Mapping[str, str] = field(default_factory=dict)
    accepted: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # what had to be checked -> what it controlled then
    order: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # "scenes", "devices" -> their lines


@dataclass(frozen=True)
class Room:
    """As the phones show it. One that Home Assistant fills is saved otherwise: no name and no icon when they are Home Assistant's and
    PSM's, and only the lines that were added by hand."""

    key: str = ""  # in its address: it never changes. "": a new one
    name: str = ""
    icon: str = "room"  # a key of icons.ROOMS
    server: str = ""  # the id of a connected system of Voice Apps
    scenes: tuple[Line, ...] = ()
    devices: tuple[Line, ...] = ()
    area: str = ""  # the one of Home Assistant that fills it, as long as the service follows its server
    hidden: bool = False  # the area is not one of the rooms: somebody removed it
    changes: Changes = Changes()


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
        if found is None:  # a group of one integration, as Zigbee2MQTT's
            found = self.attributes.get("group_entities")
        return [str(one) for one in found] if isinstance(found, list | tuple) else None

    @property
    def answers(self) -> bool:
        return self.state != "unavailable"


States = Mapping[str, Entity]  # by their ids


def domain_of(entity: str) -> str:
    return entity.partition(".")[0]


# ----- in a service ---------------------------------------------------------------------------------------------------


Words = Mapping[str, Mapping[str, Mapping[str, str]]]  # the id of a server -> a line -> its "text", its "icon", where they are changed


def rooms_of(service: Service) -> tuple[Room, ...]:
    """As they are saved."""
    return tuple(_room(room) for room in service.fields.get("rooms", ()))


def followed(service: Service) -> tuple[str, ...]:
    """The servers that fill rooms of this house."""
    return tuple(service.fields.get("automatic", ()))


def words_of(service: Service) -> Words:
    """The texts and the icons that were changed in the rooms that Home Assistant fills. They belong to a lamp, not to its room: they
    follow it to another one."""
    return service.fields.get("words", {})


def with_rooms(service: Service, rooms: Iterable[Room], *, automatic: Iterable[str] | None = None, words: Words | None = None) -> Service:
    """`automatic`, `words`: None: as they are."""
    return dataclasses.replace(service, fields={
        **service.fields, "rooms": [dataclasses.asdict(room) for room in rooms],
        **({} if automatic is None else {"automatic": list(automatic)}),
        **({} if words is None else {"words": {server: dict(lines) for server, lines in words.items() if lines}})})


def _room(saved: Mapping[str, Any]) -> Room:
    changes = saved.get("changes") or {}
    return Room(**{**saved, "scenes": tuple(map(_line, saved["scenes"])), "devices": tuple(map(_line, saved["devices"])),
                   "changes": Changes(**{**changes, "removed": tuple(changes.get("removed", ())), **{
                       key: {name: tuple(ids) for name, ids in changes.get(key, {}).items()} for key in ("accepted", "order")}})})


def _line(saved: Mapping[str, Any]) -> Line:
    controls = saved.get("controls")
    return Line(**{**saved, "controls": None if controls is None else tuple(controls), "lights": tuple(saved.get("lights", ()))})


def new_key() -> str:
    return secrets.token_hex(4)


def lights_last(scenes: Iterable[Line]) -> tuple[Line, ...]:
    """The cursor of a phone goes back to the first line after each press: the one that switches everything off is never there."""
    return tuple(sorted(scenes, key=lambda line: line.press == SWITCH_OFF))


# ----- what a scene controls ------------------------------------------------------------------------------------------


def says_what(scene: Entity) -> bool:
    """Is it known what this scene controls? Philips Hue does not list its lamps, but has nothing else."""
    return scene.members is not None or "group_name" in scene.attributes


def controlled(scene: Entity, states: States) -> list[str]:
    """What a scene, or a group, controls: its groups are opened."""
    waiting, seen, found = list(scene.members or ()), set(), []
    while waiting:
        one = waiting.pop()
        if one in seen:
            continue
        seen.add(one)
        entity, domain = states.get(one), domain_of(one)
        members = entity.members if entity else None
        waiting += members or ()
        if domain == "group":
            if members is None:  # nobody knows what is in it
                found.append(one)
        elif domain not in SWITCHED or not any(id in states for id in members or ()):  # no member, or all disabled: the group alone says it
            found.append(one)
    return sorted(found)


def outside(scene: Entity, states: States) -> list[str]:
    """What a scene controls that a phone may not: a lock, an alarm, a shutter... A scene of Home Assistant may hold anything."""
    return [id for id in controlled(scene, states) if domain_of(id) not in SWITCHED]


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
ROOM_WORDS = (
    ("living", ("salon", "sejour", "living", "lounge", "wohn", "salle tv", "sala de estar")),
    ("kitchen", ("cuisine", "kitchen", "kuche", "cocina")),
    ("dining", ("salle a manger", "dining", "essz", "comedor")),
    ("bathroom", ("salle de bain", "bain", "bath", "bad", "douche", "shower", "wc", "toilet", "bano", "aseo")),
    ("bedroom", ("chambre", "bedroom", "schlaf", "kinderz", "dormitorio", "habitacion", "suite")),
    ("office", ("bureau", "office", "study", "arbeitsz", "buro", "oficina", "despacho")),
    ("entrance", ("entree", "entrance", "hall", "couloir", "corridor", "flur", "diele", "entrada", "pasillo", "palier", "landing")),
    ("garden", ("jardin", "garden", "terras", "balcon", "balkon", "garten", "patio", "dehors", "outside", "exterieur", "exterior", "cour")),
    ("garage", ("garage", "garaje", "carport", "parking")))
SWITCH_WORDS = (("tv", ("tele", "tv", "fernseh")), ("fan", ("ventil", "fan", "lufter")),
                ("outlet", ("prise", "outlet", "plug", "socket", "steckdose", "enchufe")))


def clean(text: str) -> str:
    """A name of Home Assistant as a form gives it back: without what nobody sees, or it would be a change."""
    return "".join(" " if c == "\t" or unicodedata.category(c) == "Zs" else c for c in text
                   if c == "\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp")).strip()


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


def room_icon(name: str) -> str:
    """The icon that a room of Home Assistant has until somebody chooses another one."""
    return _by_words(name, ROOM_WORDS, "room")


def ordinary(line: Line) -> str:
    """The icon of its kind, when a page would have more different ones than a phone accepts: there are few of these."""
    if line.press in (START, SWITCH_OFF):
        return "off" if line.press == SWITCH_OFF else "scene"
    return {"light": "bulb", "sensor": "temperature"}.get(line.domain, "switch")


def text_for(entity: Entity, room: Room) -> str:
    """The text that a new line has: Philips Hue's own name of a scene; else its name, without the one of the room before it."""
    if entity.domain == "scene" and (own := clean(str(entity.attributes.get("name") or ""))):
        return own
    name, start = clean(entity.name) or entity.id, plain(room.name)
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
    """Not from "group_entities": a lamp of Philips Hue has it too, for its own segments."""
    return entity.domain == "light" and bool(entity.attributes.get("entity_id") or entity.attributes.get("is_hue_group"))


def lights_of(entity: Entity, states: States) -> list[str]:
    """The names of the lamps of a group, for the administrator: Philips Hue gives the names, the others their ids."""
    if isinstance(entity.attributes.get("lights"), list):
        return sorted(str(name) for name in entity.attributes["lights"])
    return sorted(states[id].name if id in states else id for id in entity.members or ())
