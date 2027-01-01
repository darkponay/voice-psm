"""The rooms of a house on the phones: what they show, and what a press does. Home Assistant is not there."""

import asyncio
import logging
import re
import threading
import time
from dataclasses import replace
from html import unescape
from types import SimpleNamespace

import httpx
import pytest
from conftest import COLOR_TOUCH, CORDLESS, GRAY, KITCHEN, LARGE, LIVING, TEXT_ONLY
from defusedxml import ElementTree

from voicepsm import homeassistant, icons, models
from voicepsm.phone import house, views, xml
from voicepsm.rooms import Line

ROOM = "service/1?name={}&room=aaaa1111"
SCENES = ROOM + "&show=scenes"


class Screen:
    """What a phone shows, and its presses."""

    def __init__(self, phone, answer):
        assert answer.status_code == 200 and answer.headers["content-type"].startswith("text/xml")
        self.phone, self.headers, self.root = phone, answer.headers, ElementTree.fromstring(answer.content)
        self.title, self.prompt = self.root.findtext("Title"), self.root.findtext("Prompt") or ""
        pictures = [item.findtext("URL").rpartition("/")[2] for item in self.root.iter("IconItem")]
        self.lines = [SimpleNamespace(text=item.findtext("Name"), url=item.findtext("URL"),
                                      icon=pictures[int(item.findtext("IconIndex"))] if pictures else "") for item in self.root.iter("MenuItem")]
        self.names = [line.text for line in self.lines]
        self.icons = [line.icon for line in self.lines]
        self.keys = {item.findtext("Name"): item.findtext("URL") for item in self.root.iter("SoftKeyItem")}
        self.places = [(item.findtext("Name"), int(item.findtext("Position"))) for item in self.root.iter("SoftKeyItem")]

    def press(self, line):
        """`line`: the beginning of its text."""
        found = next(one for one in self.lines if one.text.removeprefix("[x] ").removeprefix("[  ] ").startswith(line))
        return Screen(self.phone, self.phone.open(found.url))

    def key(self, name):
        return Screen(self.phone, self.phone.open(self.keys[name]))


@pytest.fixture
def show(phone, home):
    """Opens a page of a phone."""
    def show(name, address="service/1?name={}"):
        side = phone(name)
        return Screen(side, side.open(address.format(name)))

    return show


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """A person waits before a press; a test does not."""
    monkeypatch.setattr(house, "TOO_SOON_SECONDS", 0)
    monkeypatch.setattr(homeassistant, "PATIENCE_SECONDS", 0.1)
    monkeypatch.setattr(homeassistant, "LOOK_SECONDS", 0.02)


def slow(state, assistant, seconds):
    """Home Assistant answers after so many seconds: `seconds(request)`."""
    async def answer(request):
        found = assistant(request)
        await asyncio.sleep(seconds(request))
        return found

    state.house._client._transport.handler = answer


def meanwhile(what):
    """Does it beside the test. Returns what waits for the end, and gives what came out."""
    out = []
    thread = threading.Thread(target=lambda: out.append(what()))
    thread.start()
    time.sleep(0.15)  # the request is on its way
    return lambda: thread.join() or out[0]


# ----- what the phones show --------------------------------------------------------------------------------------------


def test_the_rooms(show):
    screen = show(COLOR_TOUCH)
    assert (screen.title, screen.prompt) == ("Maison", "Choisissez une pièce")
    assert screen.names == ["Salon", "Cuisine"] and screen.icons == ["living..18", "kitchen..18"]
    assert screen.places == [("Sélect.", 1), ("Quitter", 3)]  # each Update would put one more page in the memory of a 7975
    assert "expires" not in screen.headers  # the phone keeps it: "Back" of a room shows it
    assert screen.press("Salon").title == "Salon"


def test_a_room(show):
    screen = show(COLOR_TOUCH, ROOM)
    assert screen.title == "Salon" and re.fullmatch(r"Home Assistant, \d\d:\d\d", screen.prompt)
    assert screen.names == ["Scènes", "Plafond", "Lampadaire", "Télé", "Ventilateur", "Température : 20,5 °C"]
    assert screen.icons == ["scene..18", "ceiling.on.18", "floor.off.18", "tv.off.18", "fan.lost.18", "temperature..18"]
    assert screen.places == [("Sélect.", 1), ("Actual.", 2), ("Retour", 3)]
    assert screen.keys["Retour"] == "SoftKey:Exit" and "SoftKey" not in screen.keys["Actual."]
    assert "expires" in screen.headers
    assert ["press=" in line.url for line in screen.lines] == [False, True, True, False, False, False]  # nothing, lost, a sensor
    scenes = screen.press("Scènes")
    assert scenes.title == "Salon : scènes" and scenes.names == ["Film", "Lecture", "Tout éteindre"]
    assert scenes.icons == ["movie..18", "reading..18", "off..18"] and "expires" in scenes.headers
    assert scenes.key("Retour").names == screen.names  # not "Exit": this phone did not keep the room


def test_on_the_other_models(show):
    cordless = show(CORDLESS, ROOM)
    assert cordless.names == ["Scenes", "[x] Plafond", "[  ] Lampadaire", "[  ] Télé", "[?] Ventilateur", "Température: 20.5 °C"]
    assert cordless.places == [("Select", 1), ("Back", 2), ("Update", 3)] and not cordless.icons[0]
    assert show(CORDLESS).places == [("Select", 1), ("Exit", 2)]
    assert show(LARGE, ROOM).icons[1] == "ceiling.on.36"
    assert show(GRAY, ROOM).icons[1] == "ceiling.on.18"
    assert show(TEXT_ONLY, ROOM).names[1] == "[x] Plafond"  # black and white: an icon would not say it


def test_a_phone_that_shows_one_line_only(show, fake, state, monkeypatch):
    """On a 6900, the line at the bottom takes the place of the title: it is only there when it says something new."""
    monkeypatch.setattr(models, "of", lambda model: models.Model(("6945",), one_line=True))
    assert show(TEXT_ONLY).prompt == "" and show(TEXT_ONLY, ROOM).prompt == ""
    assert show(TEXT_ONLY, ROOM).press("Lampadaire").prompt == "Lampadaire: encendido"


def test_a_room_without_scenes_and_an_empty_one(show, home):
    assert show(COLOR_TOUCH, ROOM.replace("aaaa1111", "bbbb2222")).names == ["Plan de travail"]
    home(replace(LIVING, scenes=(), devices=()))
    empty = show(COLOR_TOUCH, ROOM)
    assert empty.root.findtext("Text") == "Cette pièce est vide." and empty.keys == {"Retour": "SoftKey:Exit"}
    home(KITCHEN)
    assert show(COLOR_TOUCH, ROOM).names == ["Cuisine"]  # a room that was deleted: those that are left
    home()
    assert "pièce" in show(COLOR_TOUCH).root.findtext("Text")


def test_what_a_sensor_says(show, home, assistant):
    def said(state, **more):
        assistant.states["sensor.living_temperature"] = [state, more]
        return show(COLOR_TOUCH, ROOM).names[-1].removeprefix("Température : ")

    assert said("7.125", unit_of_measurement="°C") == "7,12 °C" and said("-0.001") == "0" and said("21.0") == "21"
    assert said("1013") == "1013" and said("3.2e-3", unit_of_measurement="A") == "0 A" and said("cleaning") == "cleaning"
    assert said("12.5", unit_of_measurement="μg/m³") == "12,5 µg/m³"  # the two letters that look the same
    assert said("unavailable") == "?" and show(COLOR_TOUCH, ROOM).icons[-1] == "temperature.lost.18"
    assert said("2027-01-02T06:30:00+00:00", device_class="timestamp").startswith("2027-01-0")
    home(replace(LIVING, devices=(replace(LIVING.devices[-1], text="M" * 40),)))
    assert said("x" * 200).endswith("x" * 40) and len(show(COLOR_TOUCH, ROOM).names[-1]) == xml.LONGEST_NAME


def test_no_more_than_ten_different_icons(show, home, assistant):
    kinds = [kind for kind in icons.DEVICES if kind not in icons.MEASURES]
    lines = []
    for n, kind in enumerate(kinds + kinds):
        assistant.states[f"light.l{n}"] = ["on" if n < len(kinds) else "off", {}]
        lines.append(Line(f"light.l{n}", "", f"L{n}", kind, "switch"))
    home(replace(LIVING, devices=tuple(lines)))
    shown = show(COLOR_TOUCH, ROOM)
    assert set(shown.icons) == {"scene..18", "bulb.on.18", "bulb.off.18"} and len(shown.names) == 17
    with pytest.raises(ValueError):
        xml.icon_menu("", "", [], ["x"] * 11)
    items = [xml.Item("x", "http://x")] * 40
    assert xml.icon_menu("", "", items, ["x"]).count("<MenuItem>") == 32


def test_the_ordinary_icons_are_few_enough():
    """In each list, whatever its devices are."""
    domains = ("light", "switch", "fan", "input_boolean", "sensor")
    plain = {(house.ordinary(Line(f"{domain}.x", "", "", "")), state) for domain in domains
             for state in (("", "lost") if domain == "sensor" else ("on", "off", "lost"))}
    assert len(plain) + 1 <= xml.MAX_ICONS


# ----- a press ----------------------------------------------------------------------------------------------------------


def test_a_lamp(show, assistant):
    screen = show(COLOR_TOUCH, ROOM)
    after = screen.press("Lampadaire")
    assert assistant.orders == [("light/turn_on", "light.living_floor")]
    assert after.prompt == "Lampadaire : marche" and after.icons[2] == "floor.on.18" and "expires" in after.headers
    assert after.press("Lampadaire").prompt == "Lampadaire : arrêt"
    assert assistant.orders[1:] == [("light/turn_off", "light.living_floor")]


def test_never_the_opposite_of_what_was_shown(show, assistant):
    """Somebody else switched it on meanwhile: the phone asked for "on"."""
    screen = show(COLOR_TOUCH, ROOM)
    assistant.states["light.living_floor"][0] = "on"
    assert screen.press("Lampadaire").prompt == "Lampadaire : marche"
    assert assistant.orders == [("light/turn_on", "light.living_floor")]


def test_a_press_is_good_once(show, assistant):
    screen = show(CORDLESS, ROOM)
    assert screen.press("Lampadaire").prompt == "Lampadaire: on"
    again = screen.press("Lampadaire")  # a phone that comes back to the address, or asks twice
    assert again.prompt == "Press again" and again.names[2] == "[x] Lampadaire"
    other = show(CORDLESS, ROOM)
    show(CORDLESS, SCENES)
    assert other.press("Lampadaire").prompt == "Press again"  # no longer the last list
    assert len(assistant.orders) == 1


def test_two_requests_for_the_same_press_send_one_order(show, state, assistant):
    """A phone that did not wait for the answer, and asks again."""
    screen = show(COLOR_TOUCH, ROOM)
    slow(state, assistant, lambda request: 0.5 if request.method == "POST" else 0)
    first = meanwhile(lambda: screen.press("Lampadaire"))
    assert screen.press("Lampadaire").prompt == first().prompt == "Lampadaire : marche"
    assert assistant.orders == [("light/turn_on", "light.living_floor")]
    assert "press" not in views.VALUES  # the page "not now" asks for its address again by itself: never for a press


def test_a_late_answer_does_not_take_the_keys_of_the_list_on_the_screen(show, state, assistant):
    """The person did not wait for the end of a press, or for a slow list, and opened something else."""
    kitchen = ROOM.replace("aaaa1111", "bbbb2222")
    screen = show(COLOR_TOUCH, ROOM)
    slow(state, assistant, lambda request: 0.5 if request.method == "POST" else 0)
    end = meanwhile(lambda: screen.press("Plafond"))
    other = show(COLOR_TOUCH, kitchen)
    end()
    assert other.press("Plan").prompt == "Plan de travail : marche"
    late = [0.5]
    slow(state, assistant, lambda request: late.pop() if late else 0)
    end = meanwhile(lambda: show(COLOR_TOUCH, ROOM))
    other = show(COLOR_TOUCH, SCENES)
    end()
    assert other.press("Lecture").prompt == "Lecture : scène lancée" and len(assistant.orders) == 3


def test_a_press_of_another_phone_or_of_another_room(show, assistant):
    screen = show(COLOR_TOUCH, ROOM)
    key = re.search(r"press=\w+", screen.lines[2].url)[0]
    show(CORDLESS, ROOM)
    assert show(CORDLESS, f"{ROOM}&{key}").prompt == "Press again"
    assert show(COLOR_TOUCH, f"{ROOM.replace('aaaa1111', 'bbbb2222')}&{key}").prompt == "Appuyez encore"
    assert not assistant.orders


def test_the_first_line_waits(show, home, assistant, monkeypatch):
    """The cursor of a phone is on it after each page: a second press that comes too soon is not obeyed, and the time is not counted
    again."""
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(house, "TOO_SOON_SECONDS", 2)
    monkeypatch.setattr(house, "time", SimpleNamespace(monotonic=lambda: clock.now))
    screen = show(COLOR_TOUCH, SCENES)
    clock.now += 1.5
    screen = screen.press("Film")
    assert screen.prompt == "Appuyez encore" and not assistant.orders
    clock.now += 0.6
    assert screen.press("Film").prompt == "Film : scène lancée" and len(assistant.orders) == 1
    assert show(COLOR_TOUCH, SCENES).press("Lecture").prompt == "Lecture : scène lancée"  # not for the other lines
    assert show(COLOR_TOUCH, ROOM.replace("aaaa1111", "bbbb2222")).press("Plan").prompt == "Appuyez encore"
    assert len(assistant.orders) == 2


def test_a_program_that_looks_without_showing(phone, show, server, assistant):
    """HEAD: nothing is done, and the keys of the phone stay good."""
    screen = show(COLOR_TOUCH, ROOM)
    side, path = phone(COLOR_TOUCH), unescape(screen.lines[2].url).partition("/phone/")[2]
    headers = {"X-Forwarded-For": side.ip}
    assert server.head(f"/phone/{path}", headers=headers).status_code == 405 and not assistant.orders
    assert server.head(f"/phone/{ROOM.format(COLOR_TOUCH)}", headers=headers).status_code == 200
    assert screen.press("Lampadaire").prompt == "Lampadaire : marche"


def test_a_line_that_changed_meanwhile(show, home, assistant):
    screen = show(COLOR_TOUCH, ROOM)
    home(replace(LIVING, devices=(replace(LIVING.devices[1], press=""),)))
    assert screen.press("Lampadaire").prompt == "Appuyez encore"
    home(replace(LIVING, devices=()))
    assert show(COLOR_TOUCH, ROOM).names == ["Film", "Lecture", "Tout éteindre"] and not assistant.orders


def test_a_lamp_that_does_not_obey(show, assistant):
    assistant.stuck.add("light.living_floor")
    after = show(COLOR_TOUCH, ROOM).press("Lampadaire")
    assert after.prompt == "Lampadaire : pas confirmé" and after.icons[2] == "floor.off.18"
    del assistant.states["light.living_floor"]
    assert show(COLOR_TOUCH, ROOM).icons[2] == "floor.lost.18"


def test_a_lamp_that_is_slow(show, assistant, state, monkeypatch):
    """The new state is not there at once: it is looked at again."""
    monkeypatch.setattr(homeassistant, "PATIENCE_SECONDS", 1)
    assistant.stuck.add("light.living_floor")
    screen, looks = show(COLOR_TOUCH, ROOM), []

    def late(request):
        if request.method == "GET":
            looks.append(1)
            assistant.states["light.living_floor"][0] = "on" if len(looks) > 2 else "off"
        return assistant(request)

    state.house._client._transport = httpx.MockTransport(late)
    assert screen.press("Lampadaire").prompt == "Lampadaire : marche" and len(looks) == 3


def test_an_order_waits_no_longer_than_a_phone(show, assistant, state, monkeypatch):
    """A phone gives up after about ten seconds."""
    screen, asked = show(COLOR_TOUCH, ROOM), []
    ask = state.house._client.ask

    async def note(system, method, path, **more):
        asked.append((method, more["limit"]))
        return await ask(system, method, path, **more)

    monkeypatch.setattr(state.house._client, "ask", note)
    screen.press("Lampadaire")
    assert [method for method, _limit in asked] == ["POST", "GET"]
    assert asked[0][1] <= 3.5 and asked[1][1] <= homeassistant.PRESS_SECONDS == 5


def test_an_order_without_an_answer_is_not_sent_again(show, assistant):
    assistant.silent = True
    assert show(COLOR_TOUCH, ROOM).press("Lampadaire").prompt == "Lampadaire : marche"  # the state says it
    assistant.stuck.add("light.living_ceiling")
    assert show(COLOR_TOUCH, ROOM).press("Plafond").prompt == "Plafond : pas confirmé"
    assert show(COLOR_TOUCH, SCENES).press("Film").prompt == "Film : lancée, pas confirmée"
    assistant.stuck.add("scene.living_movie")
    assert show(COLOR_TOUCH, SCENES).press("Film").prompt == "Film : pas confirmé"
    assert len(assistant.orders) == 4


# ----- the scenes -------------------------------------------------------------------------------------------------------


def test_a_scene(show, assistant):
    assistant.does["scene.living_movie"] = {"light.living_ceiling": "off"}
    after = show(COLOR_TOUCH, SCENES).press("Film")
    assert assistant.orders == [("scene/turn_on", "scene.living_movie")]
    assert after.prompt == "Film : scène lancée" and after.icons == ["movie..18", "reading..18", "off..18"]  # nobody knows if it stays
    assert after.key("Retour").icons[1] == "ceiling.off.18"


def test_everything_off(show, assistant):
    after = show(COLOR_TOUCH, SCENES).press("Tout")
    assert assistant.orders == [("light/turn_off", "light.living")] and after.prompt == "Tout éteindre : fait"
    show(COLOR_TOUCH, SCENES).press("Tout")
    assert assistant.orders[1:] == [("light/turn_off", "light.living")]  # never "on", also when it is off
    for status in (400, 500):  # off already, or not: nobody knows what was done
        assistant.status["POST"] = status
        assert show(COLOR_TOUCH, SCENES).press("Tout").prompt == "Tout étein : peut-être en partie"


def test_a_scene_that_controls_more_than_lamps(show, home, assistant):
    """It is looked at before each start: somebody may change it in Home Assistant at any time."""
    screen = show(COLOR_TOUCH, SCENES)
    assistant.states["scene.living_movie"][1]["entity_id"] = ["light.living_ceiling", "lock.front"]
    assert screen.press("Film").prompt == "Film : refusé par PSM"
    for inside in (["group.all"], ["cover.shutter"], ["group.unknown"]):
        assistant.states["group.all"] = ["on", {"entity_id": ["light.living_floor", "alarm_control_panel.home"]}]
        assistant.states["scene.living_movie"][1]["entity_id"] = inside
        assert show(COLOR_TOUCH, SCENES).press("Film").prompt == "Film : refusé par PSM"
    del assistant.states["scene.living_movie"][1]["entity_id"]
    assert show(COLOR_TOUCH, SCENES).press("Film").prompt == "Film : refusé par PSM"  # it no longer says what it controls
    assert not assistant.orders
    home(replace(LIVING, scenes=(replace(LIVING.scenes[0], agreed=True),)))
    assert show(COLOR_TOUCH, SCENES).press("Film").prompt == "Film : scène lancée"


def test_a_scene_that_fails(show, assistant):
    assistant.status["POST"] = 500
    assert show(COLOR_TOUCH, SCENES).press("Film").prompt == "Film : peut-être en partie"
    screen = show(COLOR_TOUCH, SCENES)
    assistant.states["scene.living_movie"][0] = "unavailable"
    assistant.status["POST"] = 200
    orders = len(assistant.orders)
    assert screen.press("Film").prompt == "Film : indisponible" and len(assistant.orders) == orders
    lost = show(COLOR_TOUCH, SCENES)
    assert lost.icons[0] == "movie.lost.18" and "press=" not in lost.lines[0].url
    assert show(CORDLESS, SCENES).names == ["[?] Film", "Lecture", "Tout éteindre"]


def hue(assistant, state, **more):
    """A room of Philips Hue, with the list that says which scene it shows."""
    for id, name in (("scene.living_movie", "Film"), ("scene.living_reading", "Lecture")):
        assistant.states[id][1] = {"group_name": "Salon", "name": name, "friendly_name": f"Salon {name}", **more}
    assistant.states["select.salon_scene"] = [state, {"friendly_name": "Salon Scène", "options": ["Film", "Lecture", "Nuit"]}]


def test_the_scene_that_is_active(show, assistant):
    hue(assistant, "Lecture")
    assert show(COLOR_TOUCH, SCENES).icons == ["movie..18", "reading.active.18", "off..18"]
    assert show(CORDLESS, SCENES).names == ["[  ] Film", "[x] Lecture", "Tout éteindre"]
    hue(assistant, "unknown")
    assert show(CORDLESS, SCENES).names == ["[  ] Film", "[  ] Lecture", "Tout éteindre"]
    hue(assistant, "unavailable")
    assert show(CORDLESS, SCENES).names == ["Film", "Lecture", "Tout éteindre"]
    hue(assistant, "Film", name="Film")  # two scenes with the same name: the list gives them numbers
    assert show(CORDLESS, SCENES).names == ["Film", "Lecture", "Tout éteindre"]
    hue(assistant, "Film")
    assistant.states["select.salon_scene_2"] = assistant.states["select.salon_scene"]  # a zone with the name of the room
    assert show(CORDLESS, SCENES).names == ["Film", "Lecture", "Tout éteindre"]
    hue(assistant, "", is_active=True)
    assert show(CORDLESS, SCENES).names[0] == "[x] Film"


def test_the_check_mark_follows_the_press(show, assistant):
    hue(assistant, "Lecture")
    assistant.does["scene.living_movie"] = {"select.salon_scene": "Film"}
    assert show(COLOR_TOUCH, SCENES).press("Film").icons[:2] == ["movie.active.18", "reading..18"]


# ----- when Home Assistant does not help --------------------------------------------------------------------------------


def test_home_assistant_does_not_answer(show, state, assistant):
    screen = show(COLOR_TOUCH, ROOM)
    assistant.down = True
    after = screen.press("Lampadaire")
    assert after.prompt == "Home Assistant ne répond pas" and after.icons[1] == "ceiling.lost.18" and after.names[0] == "Scènes"
    assert show(COLOR_TOUCH, SCENES).prompt == "Home Assistant ne répond pas" and "does not answer" in state.health()["Home Assistant"]
    assistant.down = False
    assert show(COLOR_TOUCH, ROOM).icons[1] == "ceiling.on.18" and state.health()["Home Assistant"] == "no problem"
    assert not assistant.orders


def test_a_slow_home_assistant_is_written_once_in_the_log(show, state, assistant, caplog, monkeypatch):
    monkeypatch.setattr(homeassistant, "PRESS_SECONDS", 2)
    caplog.set_level(logging.WARNING, homeassistant.__name__)
    screens = [show(name, ROOM) for name in (COLOR_TOUCH, CORDLESS)]
    slow(state, assistant, lambda request: 30)
    for screen in screens:
        assert "confirm" in screen.press("Lampadaire").prompt
    said = [record.getMessage() for record in caplog.records if record.getMessage().startswith("Home Assistant:")]
    assert said == ["Home Assistant: “Home” did not answer in time."] and state.health()["Home Assistant"] == "“Home” did not answer in time."


def test_a_large_house(show, assistant):
    """More than what Voice Apps' library reads of an ordinary system."""
    assistant.states["sensor.big"] = ["x", {"text": "x" * 2_000_000}]
    assert show(COLOR_TOUCH, ROOM).icons[1] == "ceiling.on.18"


def test_after_the_pause_the_token_is_tried_again(show, state, assistant, monkeypatch):
    clock, screen, methods = SimpleNamespace(now=1000.0), show(COLOR_TOUCH, ROOM), []
    monkeypatch.setattr(homeassistant, "time", SimpleNamespace(monotonic=lambda: clock.now))

    def note(request):
        methods.append(request.method)
        return assistant(request)

    state.house._client._transport = httpx.MockTransport(note)
    assistant.token = "another"
    assert show(CORDLESS, ROOM).prompt == "Home Assistant refuses PSM"
    assert screen.press("Lampadaire").prompt == "Home Assistant refuse PSM" and methods == ["GET"]  # the order would be a second refusal
    assistant.token = "a-token"
    clock.now += homeassistant.PAUSE_SECONDS - 1
    assert show(COLOR_TOUCH, ROOM).prompt == "Home Assistant refuse PSM" and methods == ["GET"]
    clock.now += 2
    assert show(COLOR_TOUCH, ROOM).prompt.startswith("Home Assistant, ")


def test_a_token_that_is_refused_is_not_sent_again(show, state, assistant):
    """Each time counts as a wrong login: Home Assistant may refuse the address of the server for ever."""
    assistant.token = "another"
    for _ in range(3):
        assert show(COLOR_TOUCH, ROOM).prompt == "Home Assistant refuse PSM"
    assistant.token = "a-token"
    assert show(COLOR_TOUCH, ROOM).prompt == "Home Assistant refuse PSM" and not assistant.reads
    state.house.follow(())  # the token was changed in Voice Apps
    assert show(COLOR_TOUCH, ROOM).prompt.startswith("Home Assistant, ")


@pytest.mark.parametrize("status", (401, 403))
def test_an_account_that_may_only_look(show, assistant, status):
    assistant.status["POST"] = status
    after = show(COLOR_TOUCH, ROOM).press("Lampadaire")
    assert after.prompt == "Ce compte ne peut pas commander" and after.icons[2] == "floor.off.18"
    assert show(COLOR_TOUCH, SCENES).press("Film").prompt == "Ce compte ne peut pas commander"


def test_a_server_that_was_deleted(show, home):
    home(replace(LIVING, server="gone"))
    screen = show(COLOR_TOUCH, ROOM)
    assert screen.prompt == "Aucun serveur Home Assistant" and screen.icons[1] == "ceiling.lost.18"


def test_a_server_that_is_something_else(show, home, state, assistant):
    """Its identifier is the one of the room, and it is not a Home Assistant server."""
    one = state.houses[0]
    state.settings = replace(state.settings, systems=(replace(one, kind="http"),))
    reads = assistant.reads
    assert show(COLOR_TOUCH, ROOM).prompt == "Aucun serveur Home Assistant" and assistant.reads == reads


def test_an_answer_that_is_not_home_assistants(show, assistant, monkeypatch):
    assistant.states = {"x": ["on", None]}
    assert show(COLOR_TOUCH, ROOM).icons[1] == "ceiling.lost.18"
    monkeypatch.setattr(homeassistant, "_read", lambda as_json: {}["entity_id"])
    assert show(COLOR_TOUCH, ROOM).prompt == "Home Assistant ne répond pas"


def test_every_sentence_fits_the_line_at_the_bottom():
    for language, words in house_words().items():
        for key in ("press_again", "ha_down", "ha_refused", "ha_forbidden", "no_server", "choose_room"):
            assert len(words[key]) <= xml.LONGEST_TITLE, (language, key)
        for key in (*house.WITH_NAME, "done"):
            shown = house._about("M" * 40, words["colon"], words[key], xml.LONGEST_TITLE)
            assert shown.endswith(words[key]) and len(shown) <= xml.LONGEST_TITLE and shown.startswith("MMMMM"), (language, key)


def house_words():
    from voicepsm.phone.texts import TEXTS

    return TEXTS


def test_the_icons(server):
    for name in icons.ALL:
        for state in icons.STATES:
            for side in (18, 36):
                found = server.get(f"/phone/icon/{icons.key_of(name, state, side)}")
                assert found.status_code == 200 and found.content.startswith(b"\x89PNG"), name
    for wrong in ("bulb.on.20", "bulb.maybe.18", "nothing.on.18", "bulb.on", "..18"):
        assert server.get(f"/phone/icon/{wrong}").status_code == 404
