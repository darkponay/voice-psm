"""The rooms that Home Assistant fills: what comes by itself, what an administrator changes there, the pages, the phones."""

from dataclasses import replace
from urllib.parse import urlsplit

import pytest
from conftest import COLOR_TOUCH, CORDLESS, ORIGIN, field
from test_areas import given
from test_house import Screen
from test_rooms import table
from voiceapps_client.reading import read

from voicepsm import areas, automatic, homeassistant, rooms
from voicepsm.automatic import Rooms, key_of, propose
from voicepsm.phone import house as house_pages
from voicepsm.rooms import ALL_LIGHTS, ONE_ROOM, TEMPLATE, Changes, Line, Room, with_rooms
from voicepsm.store import Service
from voicepsm.web.rooms import short

PAGE = "/ui/services/1"
OFF = "all-lights:bedroom"


@pytest.fixture
def house(assistant):
    """A flat: a living room with a group, a bedroom with a bit of everything, a room with nothing for the phones."""
    a = assistant
    a.states.clear()
    for id, name in (("living", "Salon"), ("bedroom", "Chambre"), ("cellar", "Cave")):
        a.area(id, name)
    a.add("light.ceiling", "Salon Plafond", "living", "on")
    a.add("light.floor", "Salon Lampadaire", "living")
    a.add("light.living", "Salon", "living", "on", entity_id=["light.ceiling", "light.floor"])
    a.add("scene.movie", "Salon Film", "living", "unknown", entity_id=["light.ceiling", "light.floor"])
    a.add("light.bed", "Chambre Chevet", "bedroom")
    a.add("light.top", "Chambre Plafonnier", "bedroom", "on")
    a.add("scene.night", "Chambre Nuit", "bedroom", "unknown", entity_id=["light.bed", "light.top"])
    a.add("scene.hue", "Chambre Lecture", "bedroom", "unknown", group_name="Chambre", name="Lecture", is_active=False)
    a.add("sensor.heat", "Chambre Température", "bedroom", "19.5", device_class="temperature", unit_of_measurement="°C")
    a.add("switch.tv", "Chambre Prise TV", "bedroom", device_class="outlet")
    a.add("scene.sleep", "Bonne nuit", "bedroom", "unknown", entity_id=["light.bed", "light.ceiling"])
    a.add("scene.wake", "Réveil", "bedroom", "unknown", entity_id=["light.bed", "cover.shutter"])
    a.add("scene.free", "Sans pièce", "", "unknown", entity_id=["light.bed"])
    a.add("cover.shutter", "Volet", "bedroom", "open")
    return a


@pytest.fixture
def reading(house):
    """Home Assistant as it is now."""
    last = [None]

    def reading():
        last[0] = areas.read(given(house), last[0])
        return last[0]

    return reading


def whole(reading, service=None, **more):
    """The rooms of a service; of one that only follows the server when none is given."""
    service = service or with_rooms(Service(id=1, name="Maison", template=TEMPLATE), (), automatic=["1"])
    return Rooms(service, {"1": reading}, {"1": "Home", "2": "Atelier"}, "Tout éteindre", **more)


def room(reading, service=None, area="bedroom"):
    return next(one for one in whole(reading, service).every if one.room.area == area)


def texts_of(lines):
    return [line.text for line in lines]


def change(reading, service, area="bedroom", **changes):
    """An administrator saves a room. Returns the service then."""
    house = whole(reading, service)
    one = next(one for one in house.every if one.room.area == area)
    saved, words = automatic.changes_of(one, replace(one.room, **changes), house.words.get("1", {}))
    return house.service_with({one.room.key: saved}, words=("1", words))


def accept(reading, service, part, *ids, lines=()):
    """An administrator ticks these in To Check, or adds `lines` by hand, in the bedroom. Returns the service then."""
    one = room(reading(), service)
    return whole(reading(), service).service_with({one.room.key: automatic.bring(one, one.saved, part, ids, lines)})


def without(lines, *entities):
    return tuple(line for line in lines if line.entity not in entities)


# ----- what comes by itself ---------------------------------------------------------------------------------------------


def test_a_room_fills_itself(reading):
    found = whole(reading())
    assert [one.room.name for one in found.every] == ["Salon", "Chambre", "Cave"]
    assert [room.name for room in found.shown] == ["Salon", "Chambre"]  # nothing for the phones in the cellar
    living, bedroom = found.shown
    assert texts_of(living.scenes) == ["Film", "Tout éteindre"] and texts_of(living.devices) == ["Salon", "Plafond", "Lampadaire"]
    assert texts_of(bedroom.scenes) == ["Nuit", "Lecture", "Tout éteindre"]
    assert texts_of(bedroom.devices) == ["Chevet", "Plafonnier", "Température"]
    assert (living.icon, bedroom.icon) == ("living", "bedroom") and found.every[2].room.icon == "room"
    assert bedroom.key == key_of("1", "bedroom") and bedroom.scenes[0].key == "n-scene.night"
    off = bedroom.scenes[-1]
    assert (off.entity, off.press, off.icon, off.lights) == (ALL_LIGHTS, "off", "off", ("light.bed", "light.top"))
    assert living.scenes[-1].lights == ("light.living",)  # the group, and not its lamps too


def test_what_waits_for_an_administrator(reading):
    one = room(reading())
    assert {check.line.entity: (check.part, check.why, check.may) for check in one.check} == {
        "switch.tv": ("devices", "A switch may control anything", True),
        "scene.sleep": ("scenes", "Also controls the lights of Salon", True),
        "scene.wake": ("scenes", "Controls a cover: PSM never starts it", False),
        "scene.free": ("scenes", "In no room of Home Assistant, but all its lights are in this one", True)}
    assert one.to_check == 3


@pytest.mark.parametrize("more, why, may", [
    ({}, "Home Assistant does not say what it controls", True),
    ({"entity_id": []}, "Controls nothing now", True),
    ({"entity_id": ["light.gone"]}, "Controls nothing now", True),
    ({"entity_id": ["light.gone", "light.bed"]}, "", True),  # a scene keeps the lamps that no longer exist
    ({"entity_id": ["light.ceiling"]}, "Controls the lights of Salon", True),
    ({"entity_id": ["light.bed", "switch.tv"]}, "Also controls Chambre Prise TV", True),
    ({"entity_id": ["light.bed", "light.nowhere"]}, "Also controls Nulle part, in no room", True),
    ({"entity_id": ["light.bed", "group.all"]}, "Controls a cover: PSM never starts it", False),
    ({"entity_id": ["light.bed", "media_player.tv", "lock.door"]}, "Controls a lock, a media player: PSM never starts it", False)])
def test_what_a_scene_controls(house, reading, more, why, may):
    house.add("light.nowhere", "Nulle part")
    house.states["group.all"] = ["on", {"entity_id": ["light.bed", "cover.shutter"]}]
    house.add("scene.x", "Essai", "bedroom", "unknown", **more)
    now = reading()
    lines, check = propose(now, now.area("bedroom"))
    found = [(one.why, one.may) for one in check if one.line.entity == "scene.x"]
    assert found == ([(why, may)] if why else []) and any(line.entity == "scene.x" for line in lines["scenes"]) == (not why)


def test_the_temperature_of_a_room(house, reading):
    house.add("sensor.heat2", "Radiateur", "bedroom", "30", device_class="temperature")
    house.add("sensor.damp", "Humidité", "bedroom", "48", device_class="humidity")
    house.add("sensor.power", "Puissance", "bedroom", "4", device_class="power")
    sensors = lambda: [line.entity for line in room(reading()).room.devices if line.domain == "sensor"]  # noqa: E731
    assert sensors() == ["sensor.damp"]  # two temperatures: which one?
    house.areas[1]["temperature_entity_id"] = "sensor.heat2"
    assert sensors() == ["sensor.heat2", "sensor.damp"]


def test_all_the_lights(house, reading):
    assert room(reading()).room.scenes[-1].lights == ("light.bed", "light.top")
    service = change(reading(), None, devices=tuple(line for line in room(reading()).room.devices if line.entity != "light.top"))
    assert room(reading(), service).room.scenes[-1].lights == ("light.bed",)  # what was removed from the phones is not switched off there
    living = room(reading(), None, "living")
    service = change(reading(), None, "living", devices=tuple(line for line in living.room.devices if line.entity != "light.floor"))
    assert room(reading(), service, "living").room.scenes[-1].lights == ("light.ceiling",)  # nor through its group
    house.add("light.out", "Partout", "bedroom", entity_id=["light.bed", "light.ceiling"])
    assert room(reading()).room.scenes[-1].lights == ("light.bed", "light.top")  # this group waits: it is another room's too
    service = accept(reading, None, "devices", "n-light.out")
    now = room(reading(), service).room
    assert "Partout" in texts_of(now.devices) and now.scenes[-1].lights == ("light.bed", "light.top")  # also once it is a line of its own


def test_a_scene_of_no_room_that_controls_more_than_lights(house, reading):
    """What a phone never starts is not offered: a lock is in no reading, and has to be named all the same."""
    house.add("scene.leave", "Partir", "", "unknown", entity_id=["light.bed", "lock.door"])
    found = {check.line.name: (check.why, check.may) for check in room(reading()).check}
    assert found["Partir"] == ("Controls a lock: PSM never starts it", False) and found["Sans pièce"][1]
    assert room(reading()).to_check == 3


def test_a_scene_of_no_room_that_was_accepted(house, reading):
    """It stays for what it controlled then, as long as a light of the room is in it; for more, it waits again."""
    scene = house.states["scene.free"][1]
    scene["entity_id"] = ["light.bed", "light.top"]
    service = accept(reading, None, "scenes", "n-scene.free")
    house.entry("light.top")["area_id"] = "living"
    assert "Sans pièce" in texts_of(room(reading(), service).room.scenes)
    scene["entity_id"].append("light.floor")
    now = room(reading(), service)
    assert "Sans pièce" not in texts_of(now.room.scenes)
    assert [check.why for check in now.check if check.line.entity == "scene.free"] == ["Also controls the lights of Salon"]
    scene["entity_id"] = ["light.top"]
    now = room(reading(), service)
    assert "Sans pièce" not in [*texts_of(now.room.scenes), *(check.line.text for check in now.check)]  # it is the living room's now
    assert "scene.free" in [check.line.entity for check in room(reading(), service, "living").check]


def test_a_scene_that_controls_a_group_of_disabled_lamps(house, reading):
    """Many keep only the group of Zigbee2MQTT: Home Assistant still names its lamps, which have no state."""
    house.add("light.z2m", "Salon Spots", "living", group_entities=["light.off1", "light.off2"])
    house.add("scene.meal", "Chambre Repas", "bedroom", "unknown", entity_id=["light.bed", "light.z2m"])
    house.add("scene.spots", "Salon Spots doux", "living", "unknown", entity_id=["light.z2m"])
    now = reading()
    assert {check.line.entity: check.why for check in room(now).check}["scene.meal"] == "Also controls the lights of Salon"
    assert "Spots doux" in texts_of(room(now, area="living").room.scenes)


def test_all_the_lights_without_a_group_whose_lamps_are_hidden(house, reading):
    """It was removed: the group around it does not switch it off. Its lamps have no line, and another group may still have them."""
    for number in (1, 2):
        house.add(f"light.part{number}", f"Chambre Ruban {number}", "bedroom", hidden="integration")
    house.add("light.strip", "Chambre Ruban", "bedroom", entity_id=["light.part1", "light.part2"])
    house.add("light.all", "Chambre", "bedroom", is_hue_group=True, entity_id=["light.bed", "light.top", "light.strip"])
    devices = room(reading()).room.devices
    assert room(reading()).room.scenes[-1].lights == ("light.strip", "light.all")
    service = change(reading(), None, devices=without(devices, "light.strip"))
    assert room(reading(), service).room.scenes[-1].lights == ("light.bed", "light.top")
    house.add("light.same", "Chambre Bandeau", "bedroom", entity_id=["light.part1", "light.part2"])
    assert set(room(reading(), service).room.scenes[-1].lights) == {"light.same", "light.bed", "light.top"}
    # A group that only holds one that was removed, and another group around both.
    for group in ("light.all", "light.same"):
        house.forget(group)
    house.add("light.inner", "Chambre Coin", "bedroom", entity_id=["light.top"])
    house.add("light.outer", "Chambre Tour", "bedroom", entity_id=["light.bed", "light.inner"])
    service = change(reading(), service, devices=without(room(reading(), service).room.devices, "light.top"))
    assert room(reading(), service).room.scenes[-1].lights == ("light.bed",)


def test_the_names_of_home_assistant_are_as_a_form_gives_them_back(house, reading):
    """Else a Save without any change would be one."""
    house.areas[1]["name"] = " \U0001f468\u200d\U0001f469\u200d\U0001f467 Enfants\t"
    house.states["light.bed"][1]["friendly_name"] = "\U0001f468\u200d\U0001f469\u200d\U0001f467 Enfants  Chevet\u200b"
    house.states["light.top"][1]["friendly_name"] = "\tDevant "
    house.states["scene.hue"][1]["name"] = "Lecture\u00ad"
    house.areas[2]["name"] = "\u200b"
    one = room(reading()).room
    assert one.name == "\U0001f468\U0001f469\U0001f467 Enfants" and texts_of(one.devices)[:2] == ["Chevet", "Devant"]
    assert texts_of(one.scenes)[1] == "Lecture" and room(reading(), None, "cellar").room.name == "cellar"


def test_when_there_is_no_line_for_all_the_lights(house, reading):
    for id in ("scene.night", "scene.hue"):
        house.forget(id)
    assert not room(reading()).room.scenes  # it would be alone on line 1
    house.add("scene.any", "Chambre Nuit", "bedroom", "unknown", entity_id=["light.bed"])
    assert texts_of(room(reading()).room.scenes) == ["Nuit", "Tout éteindre"]
    house.add("scene.out", "Chambre Éteindre", "bedroom", "unknown", entity_id=["light.bed"])
    assert texts_of(room(reading()).room.scenes) == ["Nuit", "Éteindre"]  # a scene does it


def test_more_than_a_phone_shows(house, reading):
    for n in range(40):
        house.add(f"light.l{n}", f"Lampe {n}", "bedroom")
        house.add(f"scene.s{n}", f"Scène {n}", "bedroom", "unknown", entity_id=[f"light.l{n}"])
    one = room(reading())
    assert len(one.room.devices) == 31 and one.room.devices[-1].text == "Température"
    assert len(one.room.scenes) == 32 and one.room.scenes[-1].entity == ALL_LIGHTS and len(one.room.scenes[-1].lights) == 42
    assert len(one.left) == (43 - 31) + (43 - 32) and "Lampe 39" in texts_of(one.left)


def test_a_light_that_is_switched_off_waits_for_a_scene(house, reading):
    """It is never on line 1: when the last scene goes, it has no place, and it comes back with the next one."""
    off = Line("light.top", "Chambre Plafonnier", "Éteindre", "off", "off", key="n-light.top")
    service = accept(reading, None, "scenes", lines=[off])
    assert texts_of(room(reading(), service).room.scenes) == ["Nuit", "Lecture", "Éteindre"]
    scenes = [(house.entry(id), house.states[id]) for id in ("scene.night", "scene.hue")]
    for entry, _state in scenes:
        house.forget(entry["entity_id"])
    one = room(reading(), service)
    assert not one.room.scenes and texts_of(one.left) == ["Éteindre"]
    service = change(reading(), service, name="Ma chambre")
    for entry, state in scenes:
        house.entities.append(entry)
        house.states[entry["entity_id"]] = state
    assert texts_of(room(reading(), service).room.scenes) == ["Nuit", "Lecture", "Éteindre"]


def test_two_rooms_with_one_name(house, reading):
    house.area("other", "salon")
    house.add("light.other", "Lampe", "other")
    assert [one.room.name for one in whole(reading()).every] == ["Salon", "Chambre", "Cave", "salon (Home)"]
    by_hand = with_rooms(Service(id=1, template=TEMPLATE), [Room("aaaa1111", "Salon", "living", "1")], automatic=["1"])
    assert [one.room.name for one in whole(reading(), by_hand).every] == ["Salon", "Salon (Home)", "Chambre", "Cave", "salon (2)"]


# ----- what an administrator changes --------------------------------------------------------------------------------------


def test_nothing_changed_is_nothing_saved(reading):
    service = change(reading(), None)
    (saved,) = [room for room in rooms.rooms_of(service) if room.area == "bedroom"]
    assert (saved.name, saved.icon, saved.scenes, saved.devices) == ("", "", (), ())
    assert saved.changes.removed == () and not saved.changes.order and not rooms.words_of(service).get("1")
    assert len(rooms.rooms_of(service)) == 3  # all are saved, so none changes its place
    assert [replace(room, changes=Changes()) for room in whole(reading(), service).shown] == list(whole(reading()).shown)


def test_a_change_is_kept_and_the_rest_follows(house, reading):
    one = room(reading()).room
    lamp = replace(one.devices[0], text="Liseuse", icon="floor")
    service = change(reading(), None, name="Chambre bleue", devices=(one.devices[1], lamp, one.devices[2]))
    house.states["light.bed"][1]["friendly_name"] = "Chambre Applique"
    house.states["light.top"][1]["friendly_name"] = "Chambre Lustre"
    house.areas[1]["name"] = "Parents"
    now = room(reading(), service).room
    assert now.name == "Chambre bleue" and texts_of(now.devices) == ["Chambre Lustre", "Liseuse", "Chambre Température"]
    assert now.devices[1].icon == "floor" and now.icon == "room"  # no icon for “Parents”
    # The text that is the same as Home Assistant's name again is no longer a change.
    service = change(reading(), service, name="Parents", devices=tuple(replace(line, text=house.states[line.entity][1]["friendly_name"])
                                                                      for line in now.devices))
    saved = next(room for room in rooms.rooms_of(service) if room.area == "bedroom")
    assert saved.name == "" and set(rooms.words_of(service)["1"]) == {"n-light.bed"}  # its icon


def test_a_lamp_that_moves_keeps_its_text(house, reading):
    one = room(reading()).room
    service = change(reading(), None, devices=(replace(one.devices[0], text="Liseuse"), *one.devices[1:]))
    house.entry("light.bed")["area_id"] = "living"
    assert "Liseuse" in texts_of(room(reading(), service, "living").room.devices)
    assert "Liseuse" not in texts_of(room(reading(), service).room.devices)


def test_a_new_identifier_is_the_same_lamp(house, reading):
    one = room(reading()).room
    service = change(reading(), None, devices=(one.devices[1], replace(one.devices[0], text="Liseuse"), one.devices[2]))
    house.entry("light.bed")["entity_id"] = "light.reading"
    house.states["light.reading"] = house.states.pop("light.bed")
    lines = room(reading(), service).room.devices
    assert [(line.entity, line.text) for line in lines[:2]] == [("light.top", "Plafonnier"), ("light.reading", "Liseuse")]


def test_what_is_removed_does_not_come_back(house, reading):
    one = room(reading()).room
    service = change(reading(), None, scenes=one.scenes[1:-1], devices=one.devices[1:])
    now = room(reading(), service)
    assert texts_of(now.room.scenes) == ["Lecture"] and texts_of(now.room.devices) == ["Plafonnier", "Température"]
    house.add("light.new", "Chambre Neuve", "bedroom")
    now = room(reading(), service)
    assert texts_of(now.room.devices) == ["Plafonnier", "Neuve", "Température"]  # at the end of its kind
    back = automatic.bring(now, now.saved, "scenes", [OFF, "n-scene.night"])
    service = whole(reading(), service).service_with({now.room.key: back})
    assert texts_of(room(reading(), service).room.scenes) == ["Nuit", "Lecture", "Tout éteindre"]


def test_the_order_of_an_administrator(house, reading):
    one = room(reading()).room
    service = change(reading(), None, devices=tuple(reversed(one.devices)))
    house.add("light.new", "Chambre Neuve", "bedroom")
    house.add("light.group", "Chambre Groupe", "bedroom", entity_id=["light.new"])
    now = room(reading(), service).room
    assert texts_of(now.devices) == ["Température", "Plafonnier", "Chevet", "Groupe", "Neuve"]
    house.forget("light.top")
    assert texts_of(room(reading(), service).room.devices) == ["Température", "Chevet", "Groupe", "Neuve"]


def test_the_order_stays_while_a_lamp_is_away(house, reading):
    one = room(reading()).room
    bed, top, heat = one.devices
    service = change(reading(), None, devices=(top, bed, heat))
    house.entry("light.top")["area_id"] = "living"
    assert texts_of(room(reading(), service).room.devices) == ["Chevet", "Température"]
    saved = change(reading(), service)  # somebody saves the page without any change
    assert rooms.rooms_of(saved)[1] == room(reading(), service).saved
    house.entry("light.top")["area_id"] = "bedroom"
    assert texts_of(room(reading(), saved).room.devices) == ["Plafonnier", "Chevet", "Température"]
    assert not change(reading(), saved, devices=(bed, top, heat)).fields["rooms"][1]["changes"]["order"]  # as it would be by itself


def test_the_order_when_something_else_changes_while_a_lamp_is_away(house, reading):
    bed, top, heat = room(reading()).room.devices
    service = change(reading(), None, devices=(top, bed, heat))
    house.entry("light.top")["hidden_by"] = "user"
    service = change(reading(), service, devices=(bed,))
    assert texts_of(room(reading(), service).room.devices) == ["Chevet"]
    house.entry("light.top")["hidden_by"] = None
    assert texts_of(room(reading(), service).room.devices) == ["Plafonnier", "Chevet"]


def test_what_is_accepted(house, reading):
    one = room(reading())
    service = whole(reading()).service_with({one.room.key: automatic.bring(one, one.saved, "scenes", ["n-scene.sleep"])})
    service = whole(reading(), service).service_with({one.room.key: automatic.bring(
        one, room(reading(), service).saved, "devices", ["n-switch.tv"])})
    now = room(reading(), service)
    assert texts_of(now.room.scenes) == ["Nuit", "Lecture", "Bonne nuit", "Tout éteindre"]
    assert texts_of(now.room.devices) == ["Chevet", "Plafonnier", "Prise TV", "Température"]
    assert now.room.devices[2].press == rooms.NOTHING and now.to_check == 1
    sleep = now.room.scenes[2]
    assert set(sleep.controls) == {"light.bed", "light.top", "light.ceiling"} and not sleep.agreed
    # The agreement is for what it controlled then: one more lamp of this room is nothing new, one of the living room is.
    house.states["scene.sleep"][1]["entity_id"].append("light.top")
    assert "Bonne nuit" in texts_of(room(reading(), service).room.scenes)
    house.states["scene.sleep"][1]["entity_id"].append("light.floor")
    now = room(reading(), service)
    assert "Bonne nuit" not in texts_of(now.room.scenes) and now.to_check == 2


def test_what_was_accepted_and_removed_waits_again(house, reading):
    one = room(reading())
    service = whole(reading()).service_with({one.room.key: automatic.bring(one, one.saved, "devices", ["n-switch.tv"])})
    now = room(reading(), service).room
    service = change(reading(), service, devices=tuple(line for line in now.devices if line.entity != "switch.tv"))
    assert room(reading(), service).to_check == 3 and len(room(reading(), service).room.devices) == 3


def test_what_is_added_by_hand_stays(house, reading):
    one = room(reading())
    line = Line("light.floor", "Salon Lampadaire", "Lampadaire", "floor", "switch", key="n-light.floor")
    service = whole(reading()).service_with({one.room.key: automatic.bring(one, one.saved, "devices", [], [line])})
    assert texts_of(room(reading(), service).room.devices) == ["Chevet", "Plafonnier", "Lampadaire", "Température"]
    service = change(reading(), service, devices=tuple(replace(line, text="Lampe") if line.entity == "light.floor" else line
                                                       for line in room(reading(), service).room.devices))
    assert texts_of(room(reading(), service).room.devices) == ["Chevet", "Plafonnier", "Lampe", "Température"]
    house.entry("light.floor")["area_id"] = "bedroom"  # it is in the room now: once, as it was written by hand
    assert texts_of(room(reading(), service).room.devices).count("Lampe") == 1 and len(room(reading(), service).room.devices) == 4


def test_what_is_added_by_hand_and_has_no_place_stays(house, reading):
    """It is not on the page: a Save does not take it away."""
    line = Line("light.floor", "Salon Lampadaire", "Lampadaire", "floor", "switch", key="n-light.floor")
    service = accept(reading, None, "devices", lines=[line])
    for n in range(28):
        house.add(f"light.l{n}", f"Lampe {n}", "bedroom")
    one = room(reading(), service)
    assert len(one.room.devices) == 31 and texts_of(one.left) == ["Lampadaire"]
    service = change(reading(), service, name="Ma chambre")
    saved = room(reading(), service).saved
    assert texts_of(saved.devices) == ["Lampadaire"] and not saved.changes.order
    house.forget("light.l3")
    assert "Lampadaire" in texts_of(room(reading(), service).room.devices)


def test_what_is_added_before_the_next_reading_is_there_once(house, reading):
    """Add Scenes shows Home Assistant as it is now: the last reading may not have it yet, nor its number."""
    service = accept(reading, None, "scenes", lines=[Line("scene.new", "Chambre Dîner", "Dîner", "meal", "start")])
    assert texts_of(room(reading(), service).room.scenes) == ["Nuit", "Lecture", "Dîner", "Tout éteindre"]
    house.add("scene.new", "Chambre Dîner", "bedroom", "unknown", entity_id=["light.bed"])
    one = room(reading(), service).room
    assert texts_of(one.scenes).count("Dîner") == 1 and [line.key for line in one.scenes if line.text == "Dîner"] == ["n-scene.new"]


def test_a_line_leaves_its_own_list_only(house, reading):
    """A group that was accepted among the devices, and that the scenes switch off too."""
    house.add("light.out", "Partout", "bedroom", entity_id=["light.bed", "light.ceiling"])
    service = accept(reading, None, "devices", "n-light.out")
    service = accept(reading, service, "scenes", lines=[Line("light.out", "Partout", "Partout", "off", "off", key="n-light.out")])
    one = room(reading(), service).room
    service = change(reading(), service, scenes=without(one.scenes, "light.out"))
    one = room(reading(), service).room
    assert "Partout" not in texts_of(one.scenes) and "Partout" in texts_of(one.devices)


def test_a_text_belongs_to_the_room_that_changed_it(house, reading):
    """A sensor of the living room is the temperature of the bedroom too: each room proposes another text for it."""
    house.add("sensor.both", "Salon Température", "living", "20", device_class="temperature")
    house.areas[1]["temperature_entity_id"] = "sensor.both"
    one = room(reading()).room
    assert one.devices[-1].text == "Salon Température" and room(reading(), None, "living").room.devices[-1].text == "Température"
    service = change(reading(), None, devices=(*one.devices[:-1], replace(one.devices[-1], text="Température")))
    service = change(reading(), service, "living")
    assert room(reading(), service).room.devices[-1].text == "Température"


def test_a_switch_that_the_phones_may_press(reading):
    one = room(reading())
    service = whole(reading()).service_with({one.room.key: automatic.bring(one, one.saved, "devices", ["n-switch.tv"])})
    now = room(reading(), service).room
    service = change(reading(), service, devices=tuple(replace(line, press="switch") if line.entity == "switch.tv" else line for line in now.devices))
    assert room(reading(), service).room.devices[2].press == rooms.SWITCH
    service = change(reading(), service, devices=without(room(reading(), service).room.devices, "switch.tv"))
    assert room(reading(), accept(reading, service, "devices", "n-switch.tv")).room.devices[2].press == rooms.NOTHING  # from the start again


# ----- the rooms of a service ---------------------------------------------------------------------------------------------


BY_HAND = Room("aaaa1111", "Salon", "sofa", "1", (Line("scene.movie", "Salon Film", "Cinéma", "movie", "start"),),
               (Line("light.floor", "Salon Lampadaire", "Lampe", "floor", "switch"),))


def by_hand(*automatic_servers):
    return with_rooms(Service(id=1, name="Maison", template=TEMPLATE), [BY_HAND], automatic=automatic_servers)


def test_a_room_that_was_filled_by_hand_is_linked(reading):
    found = whole(reading(), by_hand())
    assert found.namesake("1", reading().area("living")).room.key == "aaaa1111" and found.namesake("1", reading().area("bedroom")) is None
    alone = whole(reading(), found.follow("1", ["bedroom", "cellar"]))
    assert [(one.room.name, one.follows) for one in alone.every] == [("Salon", False), ("Chambre", True), ("Cave", True)]
    assert alone.every[0].room.devices == BY_HAND.devices and alone.free_areas("1") == [reading().area("living")]
    both = whole(reading(), found.follow("1", ["living", "bedroom", "cellar"]))
    assert [(one.room.name, one.follows, one.room.key) for one in both.every][0] == ("Salon", True, "aaaa1111")
    living = both.every[0].room
    assert living.icon == "sofa" and texts_of(living.devices) == ["Lampe", "Salon", "Plafond"]  # its own line first, with its text
    assert texts_of(living.scenes) == ["Cinéma", "Tout éteindre"]


def test_the_server_is_unticked_then_ticked_again(house, reading):
    service = whole(reading(), by_hand()).follow("1", ["living", "bedroom", "cellar"])
    one = room(reading(), service).room
    service = change(reading(), service, devices=one.devices[1:])
    before = whole(reading(), service)
    alone = whole(reading(), before.unfollow("1"))
    # As they were. Only what a scene may control is no longer limited to its room: nobody would say that it has to be looked at again.
    assert alone.shown == tuple(replace(room, changes=after.changes, scenes=tuple(replace(line, controls=None) for line in room.scenes))
                                for room, after in zip(before.shown, alone.shown, strict=True))
    assert before.shown[1].scenes[0].controls and not any(one.follows for one in alone.every)
    house.add("light.new", "Chambre Neuve", "bedroom")
    assert "Neuve" not in texts_of(whole(reading(), alone.service).shown[1].devices)
    again = whole(reading(), whole(reading(), alone.service).follow("1", ["living", "bedroom", "cellar"]))
    assert [one.room.key for one in again.every] == [one.room.key for one in before.every]
    lines = texts_of(next(one for one in again.every if one.room.area == "bedroom").room.devices)
    assert "Neuve" in lines and "Chevet" not in lines and texts_of(again.every[0].room.devices) == ["Lampe", "Salon", "Plafond"]


def test_what_is_changed_comes_back_with_the_server(house, reading):
    """The line for all the lights has its text again, and a lamp that the scenes only switch off is no device again."""
    off = Line("light.top", "Chambre Plafonnier", "Plafond", "off", "off", key="n-light.top")
    one = room(reading()).room
    service = change(reading(), None, devices=without(one.devices, "light.top"),
                     scenes=(*one.scenes[:-1], replace(one.scenes[-1], text="Bonne nuit", icon="night")))
    for more in ((), (off,)):
        service = accept(reading, service, "scenes", lines=more)
        before = room(reading(), service).room
        service = whole(reading(), whole(reading(), service).unfollow("1")).follow("1", ["living", "bedroom", "cellar"])
        after = room(reading(), service).room
        assert texts_of(after.scenes) == texts_of(before.scenes) == ["Nuit", "Lecture", "Plafond" if more else "Bonne nuit"]
        assert texts_of(after.devices) == ["Chevet", "Température"] and (more or after.scenes[-1].icon == "night")


def test_what_goes_when_the_server_is_unticked(house, reading):
    """A room that Home Assistant no longer has, and one with nothing for the phones: what was changed in them is kept, and they do not
    come back as rooms without a line."""
    service = change(reading(), None, name="Ma chambre")
    service = change(reading(), service, "cellar", name="Ma cave")
    gone = house.areas.pop(1), house.areas.pop(0)
    service = whole(reading(), service).unfollow("1")
    assert not whole(reading(), service).every and [(room.area, room.name, room.hidden) for room in rooms.rooms_of(service)] == [
        ("cellar", "Ma cave", True), ("bedroom", "Ma chambre", True)]  # nothing was changed in the living room
    house.areas += gone
    service = whole(reading(), service).follow("1", ["living", "bedroom", "cellar"])
    assert {one.room.name for one in whole(reading(), service).every} == {"Ma cave", "Ma chambre", "Salon"}


def test_a_room_filled_by_hand_keeps_the_entity_ids_of_now(house, reading):
    """Once its server is unticked, no reading says any more that one was changed."""
    hand = replace(BY_HAND, devices=(replace(BY_HAND.devices[0], key="n-light.floor"),))
    service = with_rooms(Service(id=1, template=TEMPLATE), [hand], automatic=["1"])
    house.entry("light.floor")["entity_id"] = "light.corner"
    house.states["light.corner"] = house.states.pop("light.floor")
    service = whole(reading(), service).unfollow("1")
    assert [line.entity for line in Rooms(service, {}, {"1": "Home"}, "").every[0].room.devices] == ["light.corner"]


def test_all_the_lights_filled_by_hand_keep_the_entity_ids_of_now(house, reading):
    service = whole(reading()).unfollow("1")
    house.entry("light.top")["entity_id"] = "light.lamp"
    house.states["light.lamp"] = house.states.pop("light.top")
    found = whole(reading(), service)
    assert next(one for one in found.every if one.room.name == "Chambre").room.scenes[-1].lights == ("light.bed", "light.lamp")
    assert found.unfollow("1").fields["rooms"][1]["scenes"][-1]["lights"] == ("light.bed", "light.lamp")


def test_a_scene_filled_by_hand_may_change(house, reading):
    """One more lamp in it is nothing to look at, in a room that Home Assistant filled once as in the others."""
    service = accept(reading, None, "scenes", "n-scene.sleep")
    service = whole(reading(), service).unfollow("1")
    assert all(line.controls is None for one in whole(reading(), service).every for line in one.room.scenes)
    service = whole(reading(), service).follow("1", ["living", "bedroom", "cellar"])
    found = {line.entity: line.controls for line in room(reading(), service).room.scenes}
    assert found["scene.sleep"] is None and found["scene.night"] == ("light.bed", "light.top")  # the first one is a line of the room's own now


def test_each_room_has_its_own_key(house, reading):
    """Also when one that is filled by hand now has the one that its area gave it."""
    everywhere = ["living", "bedroom", "cellar"]
    service = whole(reading(), change(reading(), None, name="Ma chambre")).unfollow("1")
    area = house.areas.pop(1)
    service = whole(reading(), whole(reading(), service).follow("1", everywhere)).unfollow("1")
    house.areas.append(area)
    found = whole(reading(), whole(reading(), service).follow("1", everywhere)).every
    assert [(one.room.name, one.follows) for one in found if one.room.name.endswith("hambre")] == [("Ma chambre", False), ("Chambre", True)]
    assert len({one.room.key for one in found}) == len(found) == 4


def test_an_area_that_is_deleted_twice(house, reading):
    """Each time, its room was renamed and is filled by hand since."""
    everywhere = ["living", "bedroom", "cellar"]
    service = None
    for name in ("Un", "Deux"):
        service = whole(reading(), change(reading(), service, name=name)).unfollow("1")
        area = house.areas.pop(1)
        service = whole(reading(), service).follow("1", everywhere)
        house.areas.insert(1, area)
    found = whole(reading(), service).every
    assert {"Un", "Deux", "Chambre"} <= {one.room.name for one in found} and len({one.room.key for one in found}) == len(found) == 5


def test_the_server_of_two_rooms_with_one_name_is_deleted(house, reading):
    """The one that had its name has a number."""
    service = with_rooms(Service(id=1, template=TEMPLATE), (), automatic=["1", "2"])
    found = Rooms(service, {"1": reading(), "2": reading()}, {"1": "Home"}, "Tout éteindre")
    assert [one.room.name for one in found.every] == ["Salon", "Chambre", "Cave", "Salon (2)", "Chambre (2)", "Cave (2)"]


def test_a_room_comes_back_with_another_name(house, reading):
    """Its own one was given to another room since."""
    service = change(reading(), None, name="Nid")
    found = whole(reading(), service)
    one = next(one for one in found.every if one.room.area == "bedroom")
    service = found.service_with({one.room.key: replace(one.saved, hidden=True)})
    service = whole(reading(), change(reading(), service, "living", name="Nid")).unfollow("1")
    found = whole(reading(), whole(reading(), service).follow("1", ["living", "bedroom"]))
    assert [one.room.name for one in found.every] == ["Nid", "Chambre"]


def test_a_room_that_is_removed(house, reading):
    service = change(reading(), None, name="Ma chambre")
    found = whole(reading(), service)
    one = next(one for one in found.every if one.room.area == "bedroom")
    service = found.service_with({one.room.key: replace(one.saved, hidden=True)})
    assert [one.room.name for one in whole(reading(), service).every] == ["Salon", "Cave"]
    assert [area.id for area in whole(reading(), service).free_areas("1")] == ["bedroom"]


def test_an_area_that_is_deleted_then_made_again(house, reading):
    service = change(reading(), None, name="Ma chambre")
    area = house.areas.pop(1)
    found = whole(reading(), service)
    assert [room.changes.called for room in found.gone] == ["Chambre"] and [room.name for room in found.shown] == ["Salon"]
    house.areas.append(area)
    found = whole(reading(), service)
    assert [room.name for room in found.shown] == ["Salon", "Ma chambre"] and not found.gone


def test_a_new_area_goes_to_the_end(house, reading):
    service = whole(reading()).service_with(order=[one.room.key for one in reversed(whole(reading()).every)])
    house.area("office", "Bureau")
    house.add("light.desk", "Bureau Lampe", "office")
    assert [one.room.name for one in whole(reading(), service).every] == ["Cave", "Chambre", "Salon", "Bureau"]


def test_more_rooms_than_a_phone_shows(house, reading):
    for n in range(40):
        house.area(f"a{n}", f"Pièce {n}")
        house.add(f"light.a{n}", f"Lampe {n}", f"a{n}")
    found = whole(reading())
    assert len(found.shown) == 32 and [room.name for room in found.left] == [f"Pièce {n}" for n in range(30, 40)]


def test_before_the_first_reading(reading):
    service = change(reading(), None)
    found = Rooms(service, {}, {"1": "Home"}, "Off")
    assert [(one.room.name, one.follows, one.area) for one in found.every] == [("Salon", True, None), ("Chambre", True, None), ("Cave", True, None)]


# ----- the pages --------------------------------------------------------------------------------------------------------


def where(browser, page, **typed):
    """Save, and the address that the browser goes to."""
    _method, address, fields = page.form()
    form = {"action": ["save"]}
    for key, value in fields:
        form.setdefault(key, []).append(value)
    return browser.post(urlsplit(address).path, data={**form, **typed}, headers=ORIGIN).headers["location"].rpartition("/ui/")[2]


@pytest.fixture
def flat(state, server, fake, house):
    """A service that the server fills, as an administrator did it. Returns what reads Home Assistant again."""
    def look():
        server.portal.call(state.areas.look)

    state.store.save_service(with_rooms(Service(name="Maison", template=TEMPLATE), (), automatic=[fake.home]), "bjones")
    state.store.allow("service:1", [COLOR_TOUCH, CORDLESS])
    look()
    return look


def path(fake, area="bedroom"):
    return f"{PAGE}/rooms/{key_of(fake.home, area)}"


def shown(state):
    return state.rooms(state.store.catalog().services[1]).shown


def test_a_server_is_ticked(browser, state, fake, house):
    page = read(browser.get("/ui/services/new?template=home-assistant"))
    assert where(browser, page, name="Maison", automatic=["", fake.home]) == f"services/1/automatic?server={fake.home}"
    assert not rooms.followed(state.store.catalog().services[1])
    page = read(browser.get(f"{PAGE}/automatic?server={fake.home}"))
    assert page.title == "Automatic Rooms" and ("info", "Add successful") in page.status
    assert table(page, "Rooms of Home") == [["", "Salon", "2", "3", "", ""], ["", "Chambre", "3", "3", "3", ""], ["", "Cave", "0", "0", "", ""]]
    assert [value for key, value in page.form()[2] if key == "show"] == ["living", "bedroom", "cellar"] and "Nothing is on the phones" in page.html
    assert not state.rooms(state.store.catalog().services[1]).every  # nothing before its Save
    assert page.press(browser, "Save", headers=ORIGIN, show=["living", "bedroom"]).status_code == 303
    page = read(browser.get(PAGE))
    assert table(page, "Rooms") == [["1", "Salon", "2", "3", "", "Home Assistant", "Home", ""], ["2", "Chambre", "3", "3", "3", "Home Assistant", "Home", ""]]
    assert "Read from Home Assistant" in page.values and fake.home in state.store.kept("areas")
    assert browser.get(f"{PAGE}/automatic?server={fake.home}").headers["location"].endswith(PAGE)  # it is ticked already


def test_the_rooms_to_choose(browser, state, fake, house):
    """One that was filled by hand is not ticked; one that was filled from Home Assistant once is."""
    hand = replace(BY_HAND, server=fake.home)
    state.store.save_service(with_rooms(Service(name="Maison", template=TEMPLATE), [hand, replace(hand, key="bbbb2222", name="Ma cave", area="cellar")]), "b")
    page = read(browser.get(f"{PAGE}/automatic?server={fake.home}"))
    assert [row[5] for row in table(page, "Rooms of Home")] == [
        "Filled by hand. Tick it to fill it from Home Assistant too.", "", "Filled from Home Assistant before. It keeps its lines, and receives the others."]
    assert [value for key, value in page.form()[2] if key == "show"] == ["bedroom", "cellar"]
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert [(one.room.name, one.follows) for one in state.rooms(state.store.catalog().services[1]).every] == [
        ("Salon", False), ("Ma cave", True), ("Chambre", True)]


def test_the_rooms_change_while_they_are_chosen(browser, state, server, fake, house):
    state.store.save_service(with_rooms(Service(name="Maison", template=TEMPLATE), ()), "b")
    at = f"{PAGE}/automatic?server={fake.home}"
    page = read(browser.get(at))
    house.area("office", "Bureau")
    read(browser.get(at))
    answer = page.press(browser, "Save", headers=ORIGIN, show=["bedroom"])
    assert answer.status_code == 409 and "Home Assistant changed its rooms" in answer.status[0][1]
    assert [value for key, value in answer.form()[2] if key == "show"] == ["bedroom"]
    state.store.save_service(replace(state.store.catalog().services[1], about="Le soir"), "asmith")
    answer = answer.press(browser, "Save", headers=ORIGIN)
    assert answer.status_code == 409 and "This service was changed by asmith" in answer.status[0][1]
    assert [value for key, value in answer.form()[2] if key == "show"] == ["bedroom"]
    assert answer.press(browser, "Save", headers=ORIGIN).status_code == 303 and [room.name for room in shown(state)] == ["Chambre"]
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303  # the first page again: too late


def test_home_assistant_is_not_there_when_it_is_ticked(browser, state, fake, house):
    state.store.save_service(with_rooms(Service(name="Maison", template=TEMPLATE), ()), "b")
    house.down = True
    assert browser.get(f"{PAGE}/automatic?server={fake.home}").headers["location"].endswith(PAGE)
    assert any("could not be turned on" in text and "refuses the connection" in text for _kind, text in read(browser.get(PAGE)).status)
    assert browser.get(f"{PAGE}/automatic?server=x").status_code == 303 and browser.get("/ui/services/9/automatic?server=x").status_code == 404


def test_the_page_of_a_room(browser, state, fake, flat):
    page = read(browser.get(path(fake)))
    assert list(page.groups) == ["Room Information", "Scenes", "Devices", "To Check"] and page.toolbar[-1] == "Add Service"
    assert page.values["Home Assistant Area"] == "Chambre" and page.values["Home Assistant Server"] == "Home"
    assert [row[2] for row in table(page, "Scenes")] == ["Nuit", "Lecture", "All off"]
    assert table(page, "Scenes")[2][3] == "All the lights of the room Switches off: Chambre Chevet, Chambre Plafonnier"
    assert [row[2] for row in table(page, "To Check")][0] == "A switch may control anything"
    assert len(page.form()[2]) and [n.attrs["value"] for n in page.groups["To Check"].all("input")] == [
        short(f"n-{id}") for id in ("switch.tv", "scene.sleep", "scene.free")]  # none for the one that opens the shutter
    answer = page.press(browser, "Save", headers=ORIGIN, **{field("n-light.bed", "text"): "Liseuse", field("n-light.top", "text"): ""},
                        check=[short("n-switch.tv")], remove_scenes=[short("n-scene.hue")])
    assert answer.status_code == 303
    bedroom = shown(state)[1]
    assert texts_of(bedroom.devices) == ["Liseuse", "Plafonnier", "Prise TV", "Température"] and texts_of(bedroom.scenes) == ["Nuit", "All off"]
    page = read(browser.get(path(fake)))
    assert any("“Nothing”" in text for _kind, text in page.status) and len(table(page, "To Check")) == 3
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert read(browser.get(path(fake))).status == [("info", "No changes were specified")]


def test_home_assistant_changes_the_room_while_its_page_is_open(browser, state, house, fake, flat):
    page = read(browser.get(path(fake)))
    house.states["light.top"][1]["friendly_name"] = "Chambre Lustre"  # the same lines: nothing is refused
    flat()
    assert page.press(browser, "Save", headers=ORIGIN, name="Ma chambre").status_code == 303
    page = read(browser.get(path(fake)))
    house.add("light.new", "Chambre Neuve", "bedroom")
    flat()
    answer = page.press(browser, "Save", headers=ORIGIN, **{field("n-light.bed", "text"): "Liseuse"}, remove_devices=[short("n-light.top")])
    assert answer.status_code == 409 and "Home Assistant changed the lines" in answer.status[0][1]
    # The name that its field had was Home Assistant's: nobody typed it.
    assert [row[2] for row in table(answer, "Devices")] == ["Liseuse", "Lustre", "Neuve", "Température"]
    assert answer.press(browser, "Save", headers=ORIGIN).status_code == 303  # what was typed and ticked is still there
    assert texts_of(shown(state)[1].devices) == ["Liseuse", "Neuve", "Température"] and shown(state)[1].name == "Ma chambre"


def test_a_new_name_while_the_page_is_open_is_not_a_change(browser, state, house, fake, flat):
    page = read(browser.get(path(fake)))
    house.areas[1]["name"] = "Parents"
    house.states["light.top"][1]["friendly_name"] = "Chambre Lampe de bureau"
    flat()
    assert page.press(browser, "Save", headers=ORIGIN, **{field("n-light.bed", "text"): "Liseuse"}).status_code == 303
    service = state.store.catalog().services[1]
    assert service.fields["words"] == {fake.home: {"n-light.bed": {"text": "Liseuse"}}}
    saved = next(room for room in rooms.rooms_of(service) if room.area == "bedroom")
    assert (saved.name, saved.icon) == ("", "") and shown(state)[1].name == "Parents"


def test_what_is_ticked_is_what_the_page_said(browser, state, house, fake, flat):
    """The agreement is for what the scene controlled on the page. What is not ticked refuses nothing."""
    first, second = (read(browser.get(path(fake))) for _ in range(2))
    house.states["scene.sleep"][1]["entity_id"].append("switch.tv")
    flat()
    assert first.press(browser, "Save", headers=ORIGIN, check=[short("n-scene.free")]).status_code == 303
    assert "Sans pièce" in texts_of(shown(state)[1].scenes)
    state.store.save_service(with_rooms(state.store.catalog().services[1], ()), "bjones")
    answer = second.press(browser, "Save", headers=ORIGIN, check=[short("n-scene.sleep")])
    assert answer.status_code == 409 and "Home Assistant changed the lines" in answer.status[0][1]
    assert "Also controls the lights of Salon; Chambre Prise TV" in answer.html and "Bonne nuit" not in texts_of(shown(state)[1].scenes)
    assert answer.press(browser, "Save", headers=ORIGIN).status_code == 303 and "Bonne nuit" in texts_of(shown(state)[1].scenes)


def test_a_lamp_with_a_text_moves_while_a_page_is_open(browser, state, house, fake, flat):
    """Nobody changed the room: what was typed stays."""
    read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, **{field("n-light.bed", "text"): "Liseuse"})
    browser.get(path(fake))
    here, there, copy = (read(browser.get(at)) for at in (
        path(fake), path(fake, "living"), f"{PAGE}/rooms/new?copy={key_of(fake.home, 'bedroom')}"))
    house.entry("light.bed")["area_id"] = "living"
    flat()
    for page, name in ((here, "Ma chambre"), (there, "Séjour")):
        answer = page.press(browser, "Save", headers=ORIGIN, name=name)
        assert answer.status_code == 409 and "Home Assistant changed the lines" in answer.status[0][1] and answer.values["Name"] == name
    state.store.save_service(with_rooms(state.store.catalog().services[1], ()), "bjones")
    assert copy.press(browser, "Save", headers=ORIGIN, name="Copie").status_code == 303


def test_a_new_lamp_while_a_page_is_open_has_its_own_place(browser, state, house, fake, flat):
    """The Save that the page asks for changes no order that nobody typed; and one that was typed stays."""
    page = read(browser.get(path(fake)))
    house.add("light.new", "Chambre Neuve", "bedroom")
    flat()
    answer = page.press(browser, "Save", headers=ORIGIN, **{field("n-light.bed", "text"): "Liseuse"})
    assert answer.status_code == 409 and [row[0] for row in table(answer, "Devices")] == ["1", "2", "3", "4"]
    assert answer.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert texts_of(shown(state)[1].devices) == ["Liseuse", "Plafonnier", "Neuve", "Température"]
    assert not rooms.rooms_of(state.store.catalog().services[1])[1].changes.order
    page = read(browser.get(path(fake)))
    house.add("light.old", "Chambre Vieille", "bedroom")
    flat()
    answer = page.press(browser, "Save", headers=ORIGIN, **{field("n-sensor.heat", "order"): "1"})
    assert answer.status_code == 409 and answer.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert texts_of(shown(state)[1].devices) == ["Température", "Liseuse", "Plafonnier", "Neuve", "Vieille"]


def test_a_new_room_while_the_page_of_the_service_is_open(browser, state, house, fake, flat):
    page = read(browser.get(PAGE))
    del house.areas[0]
    house.area("office", "Bureau")
    house.add("light.desk", "Bureau Lampe", "office")
    flat()
    answer = page.press(browser, "Save", headers=ORIGIN, about="Le soir")
    assert answer.status_code == 409 and [row[:2] for row in table(answer, "Rooms")] == [["1", "Chambre"], ["2", "Cave"], ["3", "Bureau"]]
    assert answer.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert [one.room.name for one in state.rooms(state.store.catalog().services[1]).every] == ["Chambre", "Cave", "Bureau"]


def test_the_text_of_a_line_that_receives_its_number(browser, state, house, fake, flat):
    """It was added just after Home Assistant had it: the reading of the next minute gives its number."""
    house.add("light.new", "Salon Neuve", "living")
    state.house.follow(())  # the states of the last reading are forgotten
    read(browser.get(f"{path(fake)}/devices")).press(browser, "Add Selected", headers=ORIGIN, tick=["light.new", "light.floor"])
    page = read(browser.get(path(fake)))
    flat()
    answer = page.press(browser, "Save", headers=ORIGIN, **{field("light.new", "text"): "Applique"}, remove_devices=[short("n-light.floor")])
    assert answer.status_code == 409 and "Applique" in [row[2] for row in table(answer, "Devices")]
    assert answer.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert texts_of(shown(state)[1].devices) == ["Chevet", "Plafonnier", "Applique", "Température"]


def test_a_light_in_both_lists_with_one_number(browser, state, house, fake, flat):
    """It was added to the scenes before Home Assistant was read, and to the devices after: the page is saved as any other."""
    scene, light = (Line(id, "", text, "", press) for id, text, press in (("scene.movie", "Film", "start"), ("light.living", "Éteindre", "off")))
    hand = Room("aaaa1111", "Coin", "living", fake.home, (scene, light), (Line("light.living", "", "Salon", "bulb", "switch", key="n-light.living"),))
    service = state.store.catalog().services[1]
    state.store.save_service(with_rooms(service, [hand]), "bjones")
    page = read(browser.get(f"{PAGE}/rooms/aaaa1111"))
    answer = page.press(browser, "Save", headers=ORIGIN, **{field("n-light.living", "text"): "Lampes"})
    assert answer.status_code == 303
    one = state.rooms(state.store.catalog().services[1]).get("aaaa1111").room
    assert texts_of(one.scenes) == ["Film", "Éteindre"] and texts_of(one.devices) == ["Lampes"]


def test_a_lamp_without_a_name_receives_one(browser, state, house, fake, flat):
    """Its entity ID was its text: nobody typed it."""
    del house.states["light.top"][1]["friendly_name"]
    flat()
    page = read(browser.get(path(fake)))
    assert "light.top" in [row[2] for row in table(page, "Devices")]
    house.states["light.top"][1]["friendly_name"] = "Chambre Lustre"
    flat()
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert read(browser.get(path(fake))).status == [("info", "No changes were specified")] and "Lustre" in texts_of(shown(state)[1].devices)


def test_an_area_is_free_since_the_page_was_opened(browser, state, fake, flat):
    """The page of a room that is filled by hand had no field for it."""
    read(browser.get(f"{PAGE}/rooms/new")).press(browser, "Save", headers=ORIGIN, name="Atelier")
    made = next(one.room for one in state.rooms(state.store.catalog().services[1]).every if one.room.name == "Atelier")
    page = read(browser.get(f"{PAGE}/rooms/{made.key}"))
    assert "Home Assistant Area" not in page.values
    read(browser.get(f"{path(fake)}/delete")).press(browser, "Delete", headers=ORIGIN)
    assert page.press(browser, "Save", headers=ORIGIN, name="Grand atelier").status_code == 303
    one = state.rooms(state.store.catalog().services[1]).get(made.key)
    assert (one.room.name, one.follows) == ("Grand atelier", False)


def test_what_was_removed_stays_away_when_the_area_comes_back(browser, state, fake, flat):
    read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, remove_devices=[short("n-light.top")])
    browser.get(path(fake))
    page = read(browser.get(path(fake)))
    assert page.press(browser, "Save", headers=ORIGIN, area="", remove_scenes=[short("n-scene.hue")]).status_code == 303
    page = read(browser.get(path(fake)))
    assert page.values["Home Assistant Area"] == "< None >" and page.press(browser, "Save", headers=ORIGIN, area="bedroom").status_code == 303
    bedroom = shown(state)[1]
    assert texts_of(bedroom.devices) == ["Chevet", "Température"] and texts_of(bedroom.scenes) == ["Nuit", "All off"]


def test_an_area_with_another_server(browser, state, fake, flat):
    """An empty room may go to another server: not with an area of this one."""
    state.settings = replace(state.settings, systems=(*state.houses, replace(state.houses[0], id="other", name="Atelier")))
    read(browser.get(f"{path(fake)}/delete")).press(browser, "Delete", headers=ORIGIN)
    read(browser.get(f"{PAGE}/rooms/new")).press(browser, "Save", headers=ORIGIN, name="Bureau", server=fake.home)
    made = next(one.room for one in state.rooms(state.store.catalog().services[1]).every if one.room.name == "Bureau")
    page = read(browser.get(f"{PAGE}/rooms/{made.key}"))
    answer = page.press(browser, "Save", headers=ORIGIN, area="bedroom", server="other")
    assert answer.status_code == 400 and "This room is of another server." in answer.problems["area"]
    assert answer.press(browser, "Save", headers=ORIGIN, area="", server="other").status_code == 303


def test_two_servers_are_ticked_and_one_is_not_there(browser, state, house, fake, monkeypatch):
    """The page of the other one opens, and says it."""
    down = replace(state.houses[0], id="other", name="Atelier", address="http://atelier.example.net:8123")
    state.settings = replace(state.settings, systems=(down, *state.houses))
    state.store.save_service(with_rooms(Service(name="Maison", template=TEMPLATE), ()), "b")
    connection = state.house._connection

    def connect(**options):
        if options["host"] == "atelier.example.net":
            raise ConnectionRefusedError
        return connection(**options)

    monkeypatch.setattr(state.house, "_connection", connect)
    answer = browser.get(f"{PAGE}/automatic?server=other&server={fake.home}")
    assert answer.headers["location"].endswith(f"{PAGE}/automatic?server={fake.home}")
    page = read(browser.get(f"{PAGE}/automatic?server={fake.home}"))
    assert "Rooms of Home" in page.groups and any("“Atelier”" in text and "could not be turned on" in text for _kind, text in page.status)


def test_the_server_is_deleted_while_its_rooms_are_chosen(browser, state, fake, house):
    state.store.save_service(with_rooms(Service(name="Maison", template=TEMPLATE), ()), "bjones")
    page = read(browser.get(f"{PAGE}/automatic?server={fake.home}"))
    state.settings = replace(state.settings, systems=())
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303
    said = [text for _kind, text in read(browser.get(PAGE)).status]
    assert any("This server was deleted in Voice Apps." in text for text in said) and not any("bjones" in text for text in said)


def test_another_page_of_the_service_is_saved_first(browser, state, fake, flat):
    """Each Save keeps the names that Home Assistant has now: this changes none of the other rooms."""
    page, copy = (read(browser.get(at)) for at in (path(fake), f"{PAGE}/rooms/new?copy={key_of(fake.home, 'bedroom')}"))
    read(browser.get(path(fake, "living"))).press(browser, "Save", headers=ORIGIN, name="Séjour")
    assert page.press(browser, "Save", headers=ORIGIN, name="Ma chambre").status_code == 303
    answer = copy.press(browser, "Save", headers=ORIGIN, name="Copie")
    assert answer.status_code == 409 and "“Ma chambre” was changed by" in answer.status[0][1]


def test_a_copy_of_a_room_that_home_assistant_changed(browser, state, house, fake, flat):
    page = read(browser.get(f"{PAGE}/rooms/new?copy={key_of(fake.home, 'bedroom')}"))
    house.add("light.new", "Chambre Neuve", "bedroom")
    flat()
    assert page.press(browser, "Save", headers=ORIGIN, name="Copie").status_code == 303
    assert "Neuve" in texts_of(next(room for room in shown(state) if room.name == "Copie").devices)


def test_what_is_ticked_goes_first(browser, state, fake, flat):
    page = read(browser.get(path(fake)))
    answer = page.press(browser, "Save", headers=ORIGIN, area="", check=[short("n-switch.tv")])
    assert answer.status_code == 400 and "Save what is ticked in To Check first." in answer.problems["area"]
    assert [value for key, value in answer.form()[2] if key == "check"] == [short("n-switch.tv")]


def test_the_last_scene_of_a_room_goes(browser, state, fake, flat):
    """The line for all the lights goes with it, unless the room is filled by hand from then on."""
    scenes = [short("n-scene.night"), short("n-scene.hue")]
    page = read(browser.get(path(fake)))
    answer = page.press(browser, "Save", headers=ORIGIN, area="", remove_scenes=scenes)
    assert answer.status_code == 400 and "the list needs a scene too" in answer.status[0][1]
    assert answer.press(browser, "Save", headers=ORIGIN, area="bedroom").status_code == 303 and not shown(state)[1].scenes
    browser.get(path(fake))
    state.store.save_service(state.rooms(state.store.catalog().services[1]).unfollow(fake.home), "bjones")
    living = read(browser.get(path(fake, "living")))
    assert living.press(browser, "Save", headers=ORIGIN, remove_scenes=[short("n-scene.movie")]).status_code == 400


def test_what_waits_for_a_scene_is_named(browser, state, house, fake, flat):
    page = read(browser.get(f"{path(fake)}/scenes"))
    page.press(browser, "Add Selected", headers=ORIGIN, tick=["light.top"])
    for id in ("scene.night", "scene.hue"):
        house.forget(id)
    flat()
    page = read(browser.get(path(fake)))
    assert "Not on the phones before this list has a scene: Plafonnier." in page.html and "no place on the phones" not in page.html
    assert page.press(browser, "Save", headers=ORIGIN, name="Ma chambre").status_code == 303
    assert "light.top" not in [row[1] for row in read(browser.get(f"{path(fake)}/scenes")).rows]
    assert "light.top" in state.store.catalog().services[1].fields["rooms"][1]["scenes"][0]["entity"]


def test_a_room_with_a_line_by_hand_before_the_first_reading(browser, state, fake, flat):
    read(browser.get(f"{path(fake)}/devices")).press(browser, "Add Selected", headers=ORIGIN, tick=["light.floor"])
    state.areas.readings.clear()
    page = read(browser.get(path(fake)))
    assert page.status_code == 200 and any("were not read yet" in text for _kind, text in page.status)
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 409


def test_the_server_of_a_room_is_deleted(browser, state, house, fake, flat):
    """The room goes to another server, and its area does not come back beside it."""
    read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, name="Ma chambre")
    state.settings = replace(state.settings, systems=(replace(state.houses[0], id="other", name="Atelier"),))
    page = read(browser.get(path(fake)))
    assert "was deleted in Voice Apps" in page.status[0][1]
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert [(room.name, room.server) for room in shown(state)] == [("Salon", fake.home), ("Ma chambre", "other")]


def test_the_text_that_was_changed_elsewhere(browser, state, fake, flat):
    """Two administrators: the second one is told."""
    first, second = (read(browser.get(path(fake))) for _ in range(2))
    first.press(browser, "Save", headers=ORIGIN, **{field("n-light.bed", "text"): "Liseuse"})
    answer = second.press(browser, "Save", headers=ORIGIN, **{field("n-light.bed", "text"): "Applique"})
    assert answer.status_code == 409 and "was changed by" in answer.status[0][1] and shown(state)[1].devices[0].text == "Liseuse"


def test_add_scenes_puts_back_what_was_removed(browser, state, fake, flat):
    read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, remove_scenes=[short(OFF), short("n-scene.night")])
    assert texts_of(shown(state)[1].scenes) == ["Lecture"]
    page = read(browser.get(f"{path(fake)}/scenes"))
    assert ["All the lights of the room", "", "Lights", ""] in page.rows
    assert page.press(browser, "Add Selected", headers=ORIGIN, tick=[ALL_LIGHTS, "scene.night", "scene.sleep", "light.ceiling"]).status_code == 303
    # The lamp that is added is only switched off: its line takes the place of the one for all the lights.
    assert texts_of(shown(state)[1].scenes) == ["Nuit", "Lecture", "Bonne nuit", "Salon Plafond"]
    saved = next(room for room in rooms.rooms_of(state.store.catalog().services[1]) if room.area == "bedroom")
    assert [line.entity for line in saved.scenes] == ["light.ceiling"] and not saved.changes.removed and "n-scene.sleep" in saved.changes.accepted


def test_the_area_of_a_room_changes(browser, state, house, fake, flat):
    page = read(browser.get(path(fake)))
    assert page.press(browser, "Save", headers=ORIGIN, area="").status_code == 303
    found = state.rooms(state.store.catalog().services[1])
    assert [(one.room.name, one.follows) for one in found.every] == [("Salon", True), ("Chambre", False), ("Cave", True)]
    assert texts_of(found.every[1].room.devices) == ["Chevet", "Plafonnier", "Température"]
    page = read(browser.get(path(fake)))
    assert page.values["Home Assistant Area"] == "< None >" and "To Check" not in page.groups
    house.add("light.new", "Chambre Neuve", "bedroom")
    flat()
    assert len(shown(state)[1].devices) == 3  # by hand
    assert read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, area="bedroom").status_code == 303
    found = state.rooms(state.store.catalog().services[1])
    assert found.every[1].follows and texts_of(found.every[1].room.devices) == ["Chevet", "Plafonnier", "Neuve", "Température"]
    assert len(rooms.rooms_of(found.service)) == 3  # the area that was set aside is no longer there


def test_a_room_is_removed_and_added_again(browser, state, fake, flat):
    read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, **{field("n-light.bed", "text"): "Liseuse"}, name="Ma chambre")
    question = read(browser.get(path(fake))).press(browser, "Delete")
    assert any("does not bring it back by itself" in text for _kind, text in question.status)
    assert question.press(browser, "Delete", headers=ORIGIN).status_code == 303
    flat()
    assert [room.name for room in shown(state)] == ["Salon"] and browser.get(path(fake)).status_code == 404
    page = read(browser.get(f"{PAGE}/rooms/new"))
    assert page.press(browser, "Save", headers=ORIGIN, area=f"{fake.home}:bedroom").status_code == 303
    assert shown(state)[1].name == "Ma chambre" and shown(state)[1].devices[0].text == "Liseuse"


def test_add_room_and_its_name(browser, state, fake, flat):
    """A room of Home Assistant gives one; a name that was kept may be another room's now; without any of them, one is typed."""
    read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, name="Nid")
    read(browser.get(f"{path(fake)}/delete")).press(browser, "Delete", headers=ORIGIN)
    read(browser.get(path(fake, "living"))).press(browser, "Save", headers=ORIGIN, name="Nid")
    page = read(browser.get(f"{PAGE}/rooms/new"))
    answer = page.press(browser, "Save", headers=ORIGIN)
    assert answer.status_code == 400 and "is Required" in answer.problems["name"]
    bedroom = f"{fake.home}:bedroom"
    answer = answer.press(browser, "Save", headers=ORIGIN, area=bedroom)
    assert answer.status_code == 400 and "must be unique" in answer.problems["name"] and answer.values["Name"] == "Nid"
    assert answer.press(browser, "Save", headers=ORIGIN, name="Chambre", area=bedroom).status_code == 303
    assert [room.name for room in shown(state)] == ["Nid", "Chambre"]
    saved = next(room for room in rooms.rooms_of(state.store.catalog().services[1]) if room.area == "bedroom")
    assert saved.name == ""  # Home Assistant's: it follows it


def test_the_area_is_taken_while_the_page_is_open(browser, state, fake, flat):
    read(browser.get(f"{path(fake)}/delete")).press(browser, "Delete", headers=ORIGIN)
    first, second = (read(browser.get(f"{PAGE}/rooms/new")) for _ in range(2))
    assert first.press(browser, "Save", headers=ORIGIN, area=f"{fake.home}:bedroom").status_code == 303
    answer = second.press(browser, "Save", headers=ORIGIN, area=f"{fake.home}:bedroom", name="Ma chambre")
    assert answer.status_code == 400 and "can no longer be chosen" in answer.status[0][1] and len(shown(state)) == 2
    read(browser.get(f"{path(fake)}/delete")).press(browser, "Delete", headers=ORIGIN)
    read(browser.get(f"{PAGE}/rooms/new")).press(browser, "Save", headers=ORIGIN, name="Atelier")
    made = next(room for room in shown(state) if room.name == "Atelier")
    page = read(browser.get(f"{PAGE}/rooms/{made.key}"))
    state.store.save_service(state.rooms(state.store.catalog().services[1]).unfollow(fake.home), "bjones")
    answer = page.press(browser, "Save", headers=ORIGIN, area="bedroom")
    assert answer.status_code == 400 and "can no longer be chosen" in answer.status[0][1]


def test_a_server_is_ticked_then_add_room(browser, state, fake, house):
    """Add Room saves the page first: the rooms of the server come before."""
    page = read(browser.get("/ui/services/new?template=home-assistant"))
    assert where(browser, page, name="Maison", automatic=["", fake.home], action="room") == f"services/1/automatic?server={fake.home}"


def test_the_rooms_of_the_service(browser, state, house, fake, flat):
    page = read(browser.get(PAGE))
    living, bedroom = (key_of(fake.home, area) for area in ("living", "bedroom"))
    assert page.press(browser, "Save", headers=ORIGIN, **{f"rooms_{bedroom}_order": "1"}).status_code == 303
    assert [room.name for room in shown(state)] == ["Chambre", "Salon"]
    page = read(browser.get(PAGE))
    house.area("office", "Bureau")
    flat()
    answer = page.press(browser, "Save", headers=ORIGIN, name="Appartement", remove_room=[living])
    assert answer.status_code == 409 and "Home Assistant changed its rooms" in answer.status[0][1] and answer.values["Name"] == "Appartement"
    assert answer.press(browser, "Save", headers=ORIGIN).status_code == 303 and [room.name for room in shown(state)] == ["Chambre"]
    page = read(browser.get(PAGE))
    assert page.press(browser, "Save", headers=ORIGIN, automatic=[""]).status_code == 303  # the server is unticked
    assert not state.followed() and [room.name for room in shown(state)] == ["Chambre"] and len(shown(state)[0].devices) == 3
    assert table(read(browser.get(PAGE)), "Rooms")[0][5] == "Hand"


def test_what_the_page_of_the_service_says(browser, state, house, fake, flat):
    house.add("scene.lost", "Perdue", "", "unknown", entity_id=["light.ceiling", "light.bed"])
    house.add("light.lost", "Perdue")
    house.areas.pop(0)
    flat()
    page = read(browser.get(PAGE))
    assert "In no room of Home Assistant: 3 scenes, 4 lights. They do not come here by themselves." in page.html
    read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, name="Ma chambre")
    house.areas.pop(0)
    flat()
    page = read(browser.get(PAGE))
    assert "Deleted in Home Assistant, and no longer on the phones: Ma chambre." in page.html
    house.token = "another"
    assert page.press(browser, "Refresh", headers=ORIGIN).status_code == 303
    assert "refuses the token" in read(browser.get(PAGE)).values["Last Answer"]


def test_a_copy_of_the_house_follows_too(browser, state, fake, flat):
    page = read(browser.get(PAGE)).press(browser, "Copy")
    assert page.press(browser, "Save", headers=ORIGIN, name="Copie").status_code == 303
    copy = state.rooms(state.store.catalog().services[2])
    assert [one.room.name for one in copy.every if one.follows] == ["Salon", "Chambre", "Cave"]
    page = read(browser.get(path(fake))).press(browser, "Copy")
    assert "It is filled by hand" in page.status[0][1]
    assert page.press(browser, "Save", headers=ORIGIN, name="Chambre 2").status_code == 303
    made = next(one for one in state.rooms(state.store.catalog().services[1]).every if one.room.name == "Chambre 2")
    assert not made.follows and texts_of(made.room.devices) == ["Chevet", "Plafonnier", "Température"]


# ----- a room as a service ------------------------------------------------------------------------------------------------


@pytest.fixture
def alone(browser, state, fake, flat):
    """The bedroom as a service of its own."""
    page = read(browser.get(path(fake))).press(browser, "Add Service")
    assert page.title == "Service Configuration" and page.values["Name"] == "Chambre" and page.values["Room"] == "Maison: Chambre"
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303
    state.store.allow("service:2", [COLOR_TOUCH])
    return "/ui/services/2"


def test_a_room_as_a_service(browser, state, fake, alone):
    service = state.store.catalog().services[2]
    assert service.template == ONE_ROOM and service.fields == {"house": 1, "room": key_of(fake.home, "bedroom"), "called": "Chambre"}
    page = read(browser.get(alone))
    assert page.link("Edit Room").endswith(path(fake)) and "Publish to CUCM" in page.html
    assert read(browser.get(path(fake))).values["Shown by the Services"] == "Chambre"
    assert table(page, "Phones")[0][5] == "Maison, allowed by PSM" and "opens this room only" in page.html
    assert read(browser.get(path(fake))).press(browser, "Add Service").values["Name"] == "Maison: Chambre"  # the name is taken
    question = read(browser.get(alone)).press(browser, "Publish to CUCM")
    assert any("can control this room" in text for _kind, text in question.status)


def test_the_room_of_a_service_changes(browser, state, house, fake, flat, alone):
    house.areas[1]["name"] = "Parents"
    flat()
    assert any("was called “Chambre”, and is now “Parents”" in text for _kind, text in read(browser.get(alone)).status)
    read(browser.get(alone)).press(browser, "Save", headers=ORIGIN)
    assert not any("was called" in text for _kind, text in read(browser.get(alone)).status)
    page = read(browser.get(alone))
    page = page.press(browser, "Save", headers=ORIGIN, room="1:x")
    assert page.status_code == 400 and page.press(browser, "Save", headers=ORIGIN, room=f"1:{key_of(fake.home, 'living')}").status_code == 303
    assert state.store.catalog().services[2].fields["called"] == "Salon"


def test_the_room_of_a_service_is_deleted(browser, state, fake, alone):
    for page in (f"{path(fake)}/delete", f"{PAGE}/delete"):
        assert any("The service “Chambre” shows" in text for _kind, text in read(browser.get(page)).status)
    read(browser.get(PAGE)).press(browser, "Save", headers=ORIGIN, remove_room=[key_of(fake.home, "bedroom")])
    assert any("“Chambre” showed a room that is removed now" in text for _kind, text in read(browser.get(PAGE)).status)
    page = read(browser.get(alone))
    assert any("no longer exists" in text for _kind, text in page.status)
    assert set(page.press(browser, "Save", headers=ORIGIN).problems) == {"room"}


def test_without_any_room(browser, state):
    page = read(browser.get("/ui/services/new?template=home-assistant-room"))
    assert any("has a room yet" in text for _kind, text in page.status)
    assert page.press(browser, "Save", headers=ORIGIN, name="Chambre").status_code == 400


# ----- the phones -------------------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(house_pages, "TOO_SOON_SECONDS", 0)
    monkeypatch.setattr(homeassistant, "PATIENCE_SECONDS", 0.1)
    monkeypatch.setattr(homeassistant, "LOOK_SECONDS", 0.02)


@pytest.fixture
def show(phone):
    def show(address, name=COLOR_TOUCH):
        side = phone(name)
        return Screen(side, side.open(f"{address}{'&' if '?' in address else '?'}name={name}"))

    return show


def test_the_house_on_a_phone(show, house, flat):
    screen = show("service/1")
    assert screen.names == ["Salon", "Chambre"]
    bedroom = screen.press("Chambre")
    assert bedroom.names[0] == "Scènes" and [name.split(" ")[0] for name in bedroom.names[1:]] == ["Chevet", "Plafonnier", "Température"]
    scenes = bedroom.press("Scènes")
    after = scenes.press("Nuit")
    assert house.orders == [("scene/turn_on", "scene.night")] and after.names == scenes.names
    house.does["scene.hue"] = {"light.bed": "on"}
    after.press("Tout éteindre")
    assert house.orders[1] == ("light/turn_off", ["light.bed", "light.top"]) and house.states["light.top"][0] == "off"


def test_all_the_lights_when_one_does_not_answer(show, house, flat):
    house.states["light.bed"][0] = "unavailable"
    scenes = show("service/1").press("Chambre").press("Scènes")
    after = scenes.press("Tout éteindre")
    assert house.orders == [("light/turn_off", ["light.bed", "light.top"])] and after.prompt == "Tout éteindre : fait"


def test_the_scene_changed_since_the_last_reading(show, house, flat):
    """What came by itself is looked at again at the press."""
    scenes = show("service/1").press("Chambre").press("Scènes")
    house.states["scene.night"][1]["entity_id"].append("light.ceiling")
    scenes.press("Nuit")
    assert not house.orders


def test_a_scene_with_a_group_that_is_cut_at_the_wall(show, browser, house, fake, flat):
    """A group that does not answer no longer names its lamps, and is in no room: it is nothing new for the scene."""
    for number in (1, 2):
        house.add(f"light.spot{number}", f"Chambre Spot {number}", "bedroom", "on")
    house.add("light.spots", "Spots", "", "on", entity_id=["light.spot1", "light.spot2"])
    house.add("scene.soft", "Chambre Douce", "bedroom", "unknown", entity_id=["light.bed", "light.spots"])
    flat()
    scenes = show("service/1").press("Chambre").press("Scènes")
    for number in (1, 2):
        house.states[f"light.spot{number}"][0] = "unavailable"
    house.states["light.spots"] = ["unavailable", {"friendly_name": "Spots"}]
    scenes.press("Douce")
    assert house.orders == [("scene/turn_on", "scene.soft")]
    flat()
    assert "cannot start" not in read(browser.get(path(fake))).html


def test_the_account_may_switch_again(show, browser, house, flat):
    """After Refresh, the next press is sent."""
    house.status["POST"] = 401
    show("service/1").press("Chambre").press("Chevet")
    house.status["POST"] = 200
    show("service/1").press("Chambre").press("Chevet")
    assert not house.orders
    read(browser.get(PAGE)).press(browser, "Refresh", headers=ORIGIN)
    show("service/1").press("Chambre").press("Chevet")
    assert house.orders == [("light/turn_on", "light.bed")]


def test_the_room_has_another_area_while_it_is_shown(show, browser, house, fake, flat):
    """The line for all the lights is then the one of other lamps."""
    scenes = show("service/1").press("Chambre").press("Scènes")
    read(browser.get(f"{path(fake, 'living')}/delete")).press(browser, "Delete", headers=ORIGIN)
    assert read(browser.get(path(fake))).press(browser, "Save", headers=ORIGIN, area="living").status_code == 303
    assert scenes.press("Tout éteindre").prompt == "Appuyez encore" and not house.orders


def test_one_room_and_nothing_else(show, house, fake, flat, alone, browser):
    screen = show("service/2")
    assert screen.title == "Chambre" and screen.names[0] == "Scènes" and "Quitter" in screen.keys and "Retour" not in screen.keys
    living = key_of(fake.home, "living")
    for address in (f"service/2?room={living}", f"service/2?room={living}&show=scenes", "service/2?room="):
        assert show(address).title.startswith("Chambre") and "Plafond" not in show(address).names
    scenes = screen.press("Scènes")
    scenes.press("Nuit")
    assert house.orders == [("scene/turn_on", "scene.night")]
    assert scenes.keys["Retour"].startswith("http") and scenes.key("Retour").names == screen.names
    assert all("room=" not in line.url for line in (*screen.lines, *scenes.lines)) and "room=" not in "".join(screen.keys.values())


def test_a_phone_of_one_room_does_not_open_the_house(show, phone, state, fake, flat, alone):
    state.store.refuse("service:1", [COLOR_TOUCH])
    assert show("service/2").names[0] == "Scènes"
    for address in ("service/1", f"service/1?room={key_of(fake.home, 'living')}"):
        assert "Plafond" not in show(address).names and not show(address).lines
    cordless = phone(CORDLESS).open("service/2")
    assert "MenuItem" not in cordless.text  # this one may open the house, and not this service


def test_the_room_of_the_service_is_gone(show, browser, house, fake, flat, alone):
    house.areas.pop(1)
    flat()
    assert not show("service/2").lines and "Salon" not in phone_text(show("service/2"))


def phone_text(screen):
    return " ".join(text for text in screen.root.itertext())


def test_a_room_with_scenes_only(show, house, flat, alone):
    for id in ("light.bed", "light.top"):
        house.entry(id)["hidden_by"] = "user"
    house.forget("sensor.heat")
    flat()
    for screen in (show("service/2"), show("service/1").press("Chambre")):
        assert screen.names == ["Nuit", "Lecture"] or screen.names == ["Nuit", "Lecture", "Tout éteindre"]
        assert "Scènes" not in screen.names
    assert "Quitter" in show("service/2").keys and "Retour" in show("service/1").press("Chambre").keys
