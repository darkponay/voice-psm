"""The pages of the rooms of a house, and what is known of their lines."""

from dataclasses import replace

import pytest
from conftest import KITCHEN, LIVING, ORIGIN
from voiceapps_client.reading import read

from voicepsm import rooms
from voicepsm.rooms import Entity, Line, Room
from voicepsm.web.rooms import DEVICES, NO_SERVER, PARTS, SCENES, short

PAGE = "/ui/services/1"
ROOM = f"{PAGE}/rooms/aaaa1111"


def saved(state):
    return rooms.rooms_of(state.store.catalog().services[1])


def at(part, number, **fields):
    """What is typed in a line of the living room."""
    return {f"{part}_{names(part, number)[0]}_{key}": value for key, value in fields.items()}


def names(part, *numbers):
    """The lines of the living room, as the names of the fields have them."""
    return [short(getattr(LIVING, part)[number - 1].id) for number in numbers]


def table(page, name):
    """The rows of a small table, as texts, with what its fields show."""
    out = []
    for row in page.groups[name].first("table").all("tr")[1:]:
        cells = []
        for cell in row.all("td"):
            entry = next((n for n in cell.all() if n.tag in ("input", "select")), None)
            cells.append(cell.text if entry is None or entry.attrs.get("type") == "checkbox" else page._shown(entry))
        out.append(cells)
    return out


# ----- from nothing -----------------------------------------------------------------------------------------------------


def test_a_house_from_its_template_to_its_first_lines(browser, state, assistant):
    page = read(browser.get("/ui/services/new?template=home-assistant"))
    assert list(page.groups) == ["Service Information", "Home Assistant Settings", "Rooms"] and "No room yet." in page.groups["Rooms"].text
    answer = page.press(browser, "Add Room", headers=ORIGIN, name="Maison")  # saves the service first
    assert answer.status_code == 303 and saved(state) == ()
    page = read(browser.get("/ui/services/1/rooms/new"))
    assert page.title == "Room Configuration" and page.status == [("info", "Add successful")] and page.toolbar == ["Save"]
    assert page.values["Home Assistant Server"] == "Home" and page.values["Service"] == "Maison"  # the only server is chosen
    page = page.press(browser, "Save", headers=ORIGIN)
    assert page.status_code == 400 and set(page.problems) == {"name"}
    assert page.press(browser, "Save", headers=ORIGIN, name="Living Room", icon="living").status_code == 303
    (room,) = saved(state)
    assert (room.name, room.icon, room.server) == ("Living Room", "living", state.houses[0].id) and len(room.key) == 8
    page = read(browser.get(f"{PAGE}/rooms/{room.key}"))
    assert page.toolbar == ["Save", "Delete", "Copy", "Add New", "Add Service"] and "No scene yet." in page.groups["Scenes"].text

    assert page.press(browser, "Add Scenes", headers=ORIGIN).status_code == 303  # saves the room first
    page = read(browser.get(f"{PAGE}/rooms/{room.key}/scenes"))
    assert page.title == "Add Scenes to “Living Room”" and page.headings == ["Name", "Entity ID", "Type", "State Now"]
    assert any(row[1] == "scene.living_movie" and row[3].startswith("started 2026-12-31 2") for row in page.rows)
    assert ["Living Room Reading", "scene.living_reading", "Scene", "never started"] in page.rows
    assert {row[2] for row in page.rows} == {"Scene", "Light"}
    answer = page.press(browser, "Add Selected", headers=ORIGIN, tick=["light.living", "scene.living_movie", "scene.living_reading"])
    assert answer.status_code == 303
    assert saved(state)[0].scenes == (
        Line("scene.living_movie", "Living Room Movie", "Movie", "movie", "start"),
        Line("scene.living_reading", "Living Room Reading", "Reading", "reading", "start"),
        Line("light.living", "Living Room", "All off", "off", "off"))  # at the end, whatever its name is

    page = read(browser.get(f"{PAGE}/rooms/{room.key}/devices"))
    assert {row[2] for row in page.rows} == {"Light", "Switch", "Fan", "Sensor"}  # no lock, no automation
    page.press(browser, "Add Selected", headers=ORIGIN, tick=["light.living_floor", "switch.living_tv", "sensor.living_temperature"])
    assert saved(state)[0].devices == (
        Line("light.living_floor", "Living Room Floor Lamp", "Floor Lamp", "floor", "switch"),
        Line("switch.living_tv", "TV Outlet", "TV Outlet", "tv", ""),
        Line("sensor.living_temperature", "Living Room Temperature", "Temperature", "temperature", ""))
    page = read(browser.get(f"{PAGE}/rooms/{room.key}"))
    assert any("“Nothing”" in text for _kind, text in page.status)
    assert [row[4] for row in table(page, "Devices")] == ["Switch On or Off", "Nothing", "Nothing"]
    offered = [row[1] for row in read(browser.get(f"{PAGE}/rooms/{room.key}/devices")).rows]
    assert "light.living_ceiling" in offered and "light.living_floor" not in offered  # it is there already


def test_the_scenes_that_the_phones_may_not_start(browser, state, home, assistant):
    page = read(browser.get(f"{ROOM}/scenes"))
    assert page.press(browser, "Add Selected", headers=ORIGIN, tick=["scene.leaving"]).status_code == 303
    status = read(browser.get(f"{ROOM}/scenes")).status
    assert status[0] == ("error", "“Leaving” was not added: it also controls lock.front.") and len(saved(state)[0].scenes) == 3
    # Home Assistant does not say what this one controls: a question comes first.
    question = read(browser.get(f"{ROOM}/scenes")).press(browser, "Add Selected", headers=ORIGIN, tick=["scene.device"])
    assert "does not say what these scenes control" in question.status[0][1] and len(saved(state)[0].scenes) == 3
    assert question.press(browser, "Add", headers=ORIGIN).status_code == 303
    assert saved(state)[0].scenes[2] == Line("scene.device", "From a Device", "From a Device", "scene", "start", True)
    # Philips Hue does not list its lamps, and has nothing else.
    assistant.states["scene.hue"] = ["unknown", {"friendly_name": "Salon Nuit", "group_name": "Salon", "name": "Nuit"}]
    read(browser.get(f"{ROOM}/scenes")).press(browser, "Add Selected", headers=ORIGIN, tick=["scene.hue"])
    assert saved(state)[0].scenes[3] == Line("scene.hue", "Salon Nuit", "Nuit", "night", "start")


def test_a_scene_is_accepted_for_one_server(browser, state, home, assistant):
    """The one that has the same name in another house may open a lock: the phones do not start it."""
    question = read(browser.get(f"{ROOM}/scenes")).press(browser, "Add Selected", headers=ORIGIN, tick=["scene.device"])
    question.press(browser, "Add", headers=ORIGIN)
    read(browser.get(ROOM)).press(browser, "Save", headers=ORIGIN, name="Salon 2")
    assert saved(state)[0].scenes[2].agreed
    state.settings = replace(state.settings, systems=(replace(state.houses[0], id="other", name="Holiday House"),))
    copy = read(browser.get(ROOM)).press(browser, "Copy")
    assert copy.press(browser, "Save", headers=ORIGIN, name="Copie").status_code == 303
    assert read(browser.get(ROOM)).press(browser, "Save", headers=ORIGIN, name="Salon 3").status_code == 303
    for room in (saved(state)[0], saved(state)[2]):
        assert room.server == "other" and not any(line.agreed for line in room.scenes) and len(room.scenes) == 4
    assert "The phones cannot start it: Home Assistant does not say what it controls" in browser.get(ROOM).text


def test_what_a_page_did_not_offer(browser, state, home):
    """A form that somebody made, or an old page: neither a lock, nor a second line for the same lamp."""
    for entity in ("lock.front", "light.living_ceiling"):
        fields = dict(read(browser.get(f"{ROOM}/devices")).form("listform")[2])
        answer = browser.post(f"{ROOM}/devices", data={**fields, "action": "add", "selected": [entity]}, headers=ORIGIN)
        assert answer.status_code == 303 and saved(state)[0].devices == LIVING.devices


def test_a_light_alone_is_not_a_list_of_scenes(browser, state, home):
    page = read(browser.get(f"{PAGE}/rooms/bbbb2222/scenes"))
    page.press(browser, "Add Selected", headers=ORIGIN, tick=["light.living"])
    assert "needs a scene too" in read(browser.get(f"{PAGE}/rooms/bbbb2222/scenes")).status[0][1]
    answer = read(browser.get(ROOM)).press(browser, "Save", headers=ORIGIN, remove_scenes=names("scenes", 1, 2))
    assert answer.status_code == 400 and "needs a scene too" in answer.status[0][1] and saved(state)[0].scenes == LIVING.scenes


# ----- a room -----------------------------------------------------------------------------------------------------------


def test_the_page_of_a_room(browser, home):
    page = read(browser.get(ROOM))
    assert page.values["Name"] == "Salon" and page.values["Home Assistant Server"] == "Home" and "server" not in dict(page.form()[2])
    assert page.related == [("service:1", "Back To Service"), ("services", "Back To Find/List")]
    assert browser.get("/ui/go?to=service:1").headers["location"].endswith("/ui/services/1")
    assert browser.get("/ui/go?to=services").headers["location"].endswith("/ui/services")
    scenes, devices = table(page, "Scenes"), table(page, "Devices")
    assert [row[:3] for row in scenes] == [["1", "Movie", "Film"], ["2", "Reading", "Lecture"], ["3", "Off", "Tout éteindre"]]
    assert [row[4] for row in scenes] == ["Start", "Start", "Switch Off"]
    assert "Living Room Ceiling, Living Room Floor Lamp" in scenes[2][3]
    assert [row[4] for row in devices] == ["Switch On or Off", "Switch On or Off", "Nothing", "Switch On or Off", "Nothing"]
    assert "Not available now" in devices[3][3]
    pictures = [img.attrs["src"].rpartition("/")[2] for img in page.groups["Devices"].all("img")]
    assert pictures == ["ceiling.on.18", "floor.off.18", "tv.off.18", "fan.lost.18", "temperature..18"]
    assert browser.get(f"/ui/icons/{pictures[0]}").headers["content-type"] == "image/png" and browser.get("/ui/icons/x").status_code == 404


def test_what_is_wrong_now_is_shown(browser, state, home, assistant):
    del assistant.states["switch.living_tv"]
    assistant.states["scene.living_movie"][1]["entity_id"] = ["lock.front"]
    page = read(browser.get(ROOM))
    assert "Not in Home Assistant now" in table(page, "Devices")[2][3]
    assert "it also controls lock.front" in table(page, "Scenes")[0][3]
    state.house.follow(())  # nothing is remembered
    assistant.down = True
    page = read(browser.get(ROOM))
    assert page.status[0][0] == "warning" and "does not answer" in page.status[0][1] and len(table(page, "Devices")) == 5
    assert page.press(browser, "Save", headers=ORIGIN, name="Living").status_code == 303 and saved(state)[0].name == "Living"
    assert "does not answer" in read(browser.get(f"{ROOM}/devices")).status[0][1]


def test_lines_change_move_and_go(browser, state, home):
    page = read(browser.get(ROOM))
    answer = page.press(browser, "Save", headers=ORIGIN, icon="office", **at("devices", 5, order="1"), **at("devices", 1, text="Lustre"),
                        **at("devices", 3, press="switch"), **at("devices", 2, icon="bulb"), remove_devices=names("devices", 4),
                        **at("scenes", 3, order="1"), remove_scenes=names("scenes", 1))
    assert answer.status_code == 303
    room = saved(state)[0]
    assert room.icon == "office" and [line.text for line in room.devices] == ["Température", "Lustre", "Lampadaire", "Télé"]
    assert room.devices[3].press == "switch" and room.devices[2].icon == "bulb"
    assert [line.text for line in room.scenes] == ["Lecture", "Tout éteindre"]  # what switches off stays at the end
    assert saved(state)[1].name == "Cuisine"
    page = read(browser.get(ROOM))
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert read(browser.get(ROOM)).status == [("info", "No changes were specified")]


def test_what_is_refused_in_a_room(browser, state, home):
    page = read(browser.get(ROOM))
    answer = page.press(browser, "Save", headers=ORIGIN, name="cuisine", **at("devices", 1, text=""), **at("devices", 2, order="x"),
                        remove_devices=names("devices", 2))
    assert answer.status_code == 400 and set(answer.problems) == {"name", f"devices-{names('devices', 1)[0]}-text"}  # not of the line that goes away
    assert "must be unique" in answer.problems["name"] and table(answer, "Devices")[1][0] == "x"
    assert answer.press(browser, "Save", headers=ORIGIN, name="Salle", **at("devices", 1, text="Lustre")).status_code == 303
    answer = page.press(browser, "Save", headers={**ORIGIN})  # the same form twice
    assert answer.status_code == 303
    old = read(browser.get(ROOM))
    home(replace(LIVING, name="Salon 2"), KITCHEN)
    answer = old.press(browser, "Save", headers=ORIGIN, name="Mine")
    assert answer.status_code == 409 and "changed" in answer.status[0][1] and saved(state)[0].name == "Salon 2"
    missing = browser.post(f"{ROOM}/save", data={k: v for k, v in read(browser.get(ROOM)).form()[2] if k != "whole"}, headers=ORIGIN)
    assert missing.status_code == 400


def test_a_copy_and_a_deletion(browser, state, home):
    page = read(browser.get(ROOM)).press(browser, "Copy")
    assert "This is a copy of “Salon”" in page.status[0][1] and page.values["Name"] == ""
    assert page.press(browser, "Save", headers=ORIGIN, name="Étage").status_code == 303
    copy = saved(state)[2]
    assert copy.scenes == LIVING.scenes and copy.devices == LIVING.devices and copy.key not in ("", "aaaa1111") and copy.icon == "living"
    question = read(browser.get(ROOM)).press(browser, "Delete")
    assert "permanently delete this Room" in question.status[0][1] and question.values["Devices"] == "5"
    assert question.press(browser, "Delete", headers=ORIGIN).status_code == 303
    assert [room.name for room in saved(state)] == ["Cuisine", "Étage"]
    page = browser.get(ROOM)
    assert page.status_code == 404 and read(page).title == "Room Configuration"
    for path in (f"{ROOM}/delete", f"{ROOM}/scenes", "/ui/services/9/rooms/new", "/ui/services/9/rooms/aaaa1111"):
        assert browser.get(path).status_code == 404, path


def test_the_room_that_was_copied_is_no_longer_there(browser, state, home):
    first, second = (read(browser.get(ROOM)).press(browser, "Copy") for _ in range(2))
    read(browser.get(ROOM)).press(browser, "Save", headers=ORIGIN, name="Salon 2")
    answer = first.press(browser, "Save", headers=ORIGIN, name="Étage")
    assert answer.status_code == 409 and "“Salon 2” was changed by" in answer.status[0][1] and answer.title == "Room Configuration"
    assert answer.press(browser, "Save", headers=ORIGIN, name="Étage").status_code == 303 and len(saved(state)[2].devices) == 5
    read(browser.get(f"{ROOM}/delete")).press(browser, "Delete", headers=ORIGIN)
    answer = second.press(browser, "Save", headers=ORIGIN, name="Grenier")
    assert answer.status_code == 409 and "was deleted while this page was open" in answer.status[0][1]
    assert answer.press(browser, "Save", headers=ORIGIN, name="Grenier").status_code == 303 and not saved(state)[2].devices


# ----- the page of the service --------------------------------------------------------------------------------------------


def test_the_rooms_on_the_page_of_their_service(browser, state, home):
    page = read(browser.get(PAGE))
    assert list(page.groups)[:4] == ["Service Information", "Home Assistant Settings", "Rooms", "CUCM Service"]
    assert table(page, "Rooms") == [["1", "Salon", "3", "5", "", "Hand", "Home", ""], ["2", "Cuisine", "0", "1", "", "Hand", "Home", ""]]
    assert page.link("Salon").endswith(ROOM)
    assert page.press(browser, "Save", headers=ORIGIN, rooms_bbbb2222_order="1").status_code == 303
    assert [room.name for room in saved(state)] == ["Cuisine", "Salon"]
    answer = read(browser.get(PAGE)).press(browser, "Save", headers=ORIGIN, rooms_bbbb2222_order="x", remove_room=["aaaa1111"])
    assert answer.status_code == 400 and set(answer.problems) == {"rooms-bbbb2222-order"} and "Room 1: Order" in answer.status[0][1]
    assert answer.press(browser, "Save", headers=ORIGIN, rooms_bbbb2222_order="1").status_code == 303
    assert [room.name for room in saved(state)] == ["Cuisine"]
    answer = read(browser.get(PAGE)).press(browser, "Add Room", headers=ORIGIN)
    assert answer.status_code == 303 and read(browser.get(PAGE)).status == [("info", "Status: Ready")]  # nothing to say: nothing changed


def test_a_copy_of_the_service_has_its_rooms(browser, state, home):
    page = read(browser.get(PAGE)).press(browser, "Copy")
    assert [row[1] for row in table(page, "Rooms")] == ["Salon", "Cuisine"]
    assert page.press(browser, "Save", headers=ORIGIN, name="Copie", remove_room=["bbbb2222"]).status_code == 303
    copy = state.store.catalog().services[2]
    assert [room.name for room in rooms.rooms_of(copy)] == ["Salon"] and len(saved(state)) == 2


def test_a_question_before_the_house_is_on_every_phone(browser, home):
    page = read(browser.get(PAGE)).press(browser, "Publish to CUCM")
    assert any("every phone of CUCM can control the house" in text for _kind, text in page.status)


def test_without_a_server(browser, state, home, fake):
    home(replace(LIVING, server="gone"), replace(KITCHEN, scenes=(), devices=()))
    assert table(read(browser.get(PAGE)), "Rooms")[0][6] == "deleted in Voice Apps"
    page = read(browser.get(ROOM))
    assert "was deleted in Voice Apps" in page.status[0][1]
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303  # the only server takes its place
    assert saved(state)[0].server == state.houses[0].id and len(saved(state)[0].devices) == 5
    state.settings = replace(state.settings, systems=())
    assert ("warning", NO_SERVER) in read(browser.get(PAGE)).status and ("warning", NO_SERVER) in read(browser.get(ROOM)).status
    answer = read(browser.get(f"{PAGE}/rooms/new")).press(browser, "Save", headers=ORIGIN, name="Étage")
    assert answer.status_code == 400 and "server" in answer.problems


def test_the_server_is_deleted_while_a_page_is_open(browser, state, home):
    """Its page has no field for the server: what was typed is kept, and the page then asks for another server."""
    page = read(browser.get(ROOM))
    copy = page.press(browser, "Copy")
    before = saved(state)[0].server
    state.settings = replace(state.settings, systems=())
    assert copy.press(browser, "Save", headers=ORIGIN, name="Copie").status_code == 303
    assert page.press(browser, "Save", headers=ORIGIN, name="Salon 2").status_code == 303
    assert [(room.name, room.server) for room in saved(state)[::2]] == [("Salon 2", before), ("Copie", before)]


def test_as_many_as_a_phone_shows(browser, state, home, assistant):
    home(*(replace(KITCHEN, key=f"{n:08}", name=f"Room {n}") for n in range(32)))
    assert "Add Room" not in browser.get(PAGE).text and "32 rooms at most." in browser.get(PAGE).text
    assert browser.get(f"{PAGE}/rooms/new").headers["location"].endswith(PAGE)
    for n in range(40):
        assistant.states[f"light.l{n}"] = ["on", {"friendly_name": f"Lamp {n}"}]
    state.house.follow(())
    page = read(browser.get(f"{PAGE}/rooms/00000000/devices"))
    page.press(browser, "Add Selected", headers=ORIGIN, tick=[f"light.l{n}" for n in range(31)])
    assert "31 devices at most" in read(browser.get(f"{PAGE}/rooms/00000000/devices")).status[0][1]
    page = read(browser.get(f"{PAGE}/rooms/00000000/devices"))
    page.press(browser, "Add Selected", headers=ORIGIN, tick=[f"light.l{n}" for n in range(30)])
    assert len(saved(state)[0].devices) == 31 and "Add Devices" not in browser.get(f"{PAGE}/rooms/00000000").text


# ----- what is known of an entity -------------------------------------------------------------------------------------------


def entity(id, name, **more):
    return Entity(id, "on", {"friendly_name": name, **more})


@pytest.mark.parametrize("name, icon", [
    ("Salon Film", "movie"), ("Bonne nuit", "night"), ("Réveil", "morning"), ("Tamisé", "dimmed"), ("Plein feu", "bright"),
    ("Tout éteindre", "off"), ("Lecture", "reading"), ("Dîner", "meal"), ("Fête", "party"), ("Détente", "relax"), ("Arc", "scene"),
    ("Living Room Relax", "relax"), ("Guten Morgen", "morning"), ("Cine", "movie"), ("Satellite", "scene")])
def test_the_icon_of_a_new_scene(name, icon):
    assert rooms.icon_for(entity("scene.x", name), scene=True) == icon


@pytest.mark.parametrize("id, name, more, icon", [
    ("light.x", "Plafonnier", {}, "ceiling"), ("light.x", "Lampe de chevet", {}, "table"), ("light.x", "Lampadaire", {}, "floor"),
    ("light.x", "Hue 1", {}, "bulb"), ("switch.x", "Télé", {}, "tv"), ("switch.x", "Pump", {"device_class": "outlet"}, "outlet"),
    ("switch.x", "Pump", {}, "switch"), ("fan.x", "Any", {}, "fan"), ("sensor.x", "Any", {"device_class": "humidity"}, "humidity"),
    ("input_boolean.x", "Guests", {}, "switch")])
def test_the_icon_of_a_new_device(id, name, more, icon):
    assert rooms.icon_for(entity(id, name, **more), scene=False) == icon


def test_what_may_be_a_gate_is_only_shown_at_first():
    for id in ("switch.a", "fan.a", "input_boolean.a", "sensor.a"):
        assert rooms.line_for(Entity(id, "on", {}), Room(), scene=False).press == rooms.NOTHING, id
    assert rooms.line_for(Entity("light.a", "on", {}), Room(), scene=False).press == rooms.SWITCH


def test_the_text_of_a_new_line():
    room = Room(name="Salon")
    assert rooms.text_for(entity("light.x", "Salon - lampe"), room) == "Lampe"
    assert rooms.text_for(entity("light.x", "Salon"), room) == "Salon"
    assert rooms.text_for(entity("light.x", "Salonnière"), room) == "Salonnière"
    assert rooms.text_for(entity("light.x", "Télé du salon"), room) == "Télé du salon"
    assert rooms.text_for(Entity("light.x", "on", {}), room) == "light.x"
    assert rooms.line_for(entity("light.x", "Salon", is_hue_group=True), room, scene=True, all_off="Tout éteindre").text == "Tout éteindre"
    assert rooms.line_for(entity("light.x", "Lampadaire"), room, scene=True, all_off="Tout éteindre").text == "Lampadaire"
    assert len(rooms.line_for(entity("light.x", "x" * 200), room, scene=False).text) == rooms.LONGEST_TEXT


def test_every_icon_that_is_proposed_exists():
    assert {icon for icon, _words in rooms.SCENE_WORDS} <= dict(SCENES.icons).keys()
    assert {icon for icon, _words in (*rooms.LIGHT_WORDS, *rooms.SWITCH_WORDS)} <= dict(DEVICES.icons).keys()
    assert [part.most for part in PARTS] == [32, 31]
