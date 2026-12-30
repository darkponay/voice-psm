"""What the phones receive: the right form for each model, in their language, and nothing for the others."""

import dataclasses
import io
import itertools
import logging
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import ADDRESS, COLOR_TOUCH, CORDLESS, GRAY, LARGE, LYON, PHONES, TEXT_ONLY, image_file, place, weather_service
from PIL import Image
from voiceapps_client.phones import Verdict

from voicepsm import models, pictures, weather
from voicepsm.phone import xml
from voicepsm.phone.texts import LANGUAGES, TEXTS
from voicepsm.phone.views import hour_lines
from voicepsm.satellite import Map
from voicepsm.store import Entry, Menu, Service
from voicepsm.templates import DISTANCES, VIEWS
from voicepsm.weather import KINDS

EVERY_PHONE = [phone[0] for phone in PHONES]


@pytest.fixture
def house(state):
    """A menu with icons (House) that opens the weather, a text, a plan of the rooms and the picture of the garden."""
    store = state.store
    sun = store.save_service(weather_service("Weather"), "bjones")
    text = store.save_service(Service(name="Message", template="text", fields={"text": "Été <1>\nligne 2 – œuf"}), "bjones")
    garden = store.save_service(Service(name="Garden", template="picture", fields={"wide": True, "text": ""}), "bjones",
                                pictures.take("garden.jpg", image_file((640, 480), kind="JPEG")))
    plan = store.save_menu(Menu(name="Plan", kind="picture", entries=(
        Entry("Kitchen", f"service:{text}", zone=(0, 0, 100, 100)), Entry("Nowhere", f"service:{text}"),
        Entry("Garden", f"service:{garden}", zone=(150, 0, 300, 200)))), "bjones", pictures.take("plan.png", image_file((300, 200))))
    house = store.save_menu(Menu(name="House", title="Maison", kind="icons", entries=(
        Entry("", f"service:{sun}", "weather"), Entry("Note & more", f"service:{text}"),
        Entry("Rooms", f"menu:{plan}", "menu"))), "bjones")
    store.allow(f"menu:{house}", EVERY_PHONE)
    return {"weather": f"service/{sun}", "text": f"service/{text}", "garden": f"service/{garden}", "plan": f"menu/{plan}",
            "house": f"menu/{house}"}


def page(answer):
    """The object of an answer, checked as a phone would."""
    assert answer.status_code == 200 and answer.headers["content-type"] == "text/xml; charset=utf-8"
    assert answer.text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n')
    root = ET.fromstring(answer.content)
    assert root[0].tag == "Title" and root.findtext("Prompt") != ""  # an empty line at the bottom could hide the title
    assert len(root.findtext("Title")) <= 32 and all(len(url.text) <= 256 for url in root.iter("URL"))
    return root


def png(answer):
    assert answer.status_code == 200 and answer.headers["content-type"] == "image/png", answer.text
    return Image.open(io.BytesIO(answer.content))


def names(root):
    return [e.text for e in root.iterfind("MenuItem/Name")]


def keys(root):
    return [(k.findtext("Name"), k.findtext("Position")) for k in root.iterfind("SoftKeyItem")]


def links(root):
    """What each softkey opens."""
    return {k.findtext("Name"): k.findtext("URL") for k in root.iterfind("SoftKeyItem")}


def test_a_menu_with_icons_and_its_plain_form(phone, house):
    answer = phone(COLOR_TOUCH).open(house["house"])
    root = page(answer)
    assert root.tag == "CiscoIPPhoneIconFileMenu" and root.findtext("Title") == "Maison"
    assert names(root) == ["Weather", "Note & more", "Rooms"] and "expires" not in answer.headers
    assert [e.text for e in root.iterfind("MenuItem/IconIndex")] == ["0", "1", "2"]
    for icon in root.iterfind("IconItem/URL"):
        assert png(phone(COLOR_TOUCH).open(icon.text)).size == (18, 18)
    link = root.findtext("MenuItem/URL")
    assert link == f"http://testserver/ui/phone/{house['weather']}?name={COLOR_TOUCH}"


def test_a_cordless_phone_never_fetches_two_files_for_a_page(phone, house):
    """A real 7925 often gets lost with the icons of a menu, and then opens nothing more for half a minute: it has the list."""
    root = page(phone(CORDLESS).open(house["house"]))
    assert root.tag == "CiscoIPPhoneMenu" and names(root) == ["Weather", "Note & more", "Rooms"]
    for ref in house.values():
        root = page(phone(CORDLESS).open(ref))
        assert len(root.findall("URL") + root.findall("IconItem")) <= 1, ref


def test_every_link_of_a_menu_opens_on_every_phone(phone, house):
    for name in EVERY_PHONE:
        asks, seen, todo = phone(name), set(), [house["house"]]
        while todo:
            answer = asks.open(todo.pop())
            if answer.headers["content-type"] == "image/png":
                continue
            root = page(answer)
            assert root.findtext("Title") not in ("Access denied", "Accès refusé", "Zugriff verweigert", "Acceso denegado"), name
            for url in root.iter("URL"):
                if url.text.startswith("http") and url.text not in seen:
                    seen.add(url.text)
                    todo.append(url.text)
        assert len(seen) >= 4, name


def test_a_picture_menu_is_touched(phone, house):
    root = page(phone(COLOR_TOUCH).open(house["plan"]))
    assert root.tag == "CiscoIPPhoneGraphicFileMenu" and root.findtext("Prompt") == "Touchez l'image"
    assert names(root) == ["Kitchen", "Garden"] and keys(root) == [("Liste", "1"), ("Quitter", "3")]
    # 300 x 200 becomes 252 x 168 in the middle of 298 x 168: 23 points at the left.
    first = root.find("MenuItem/TouchArea").attrib
    assert first == {"X1": "23", "Y1": "0", "X2": "107", "Y2": "84"}
    picture = png(phone(COLOR_TOUCH).open(root.findtext("URL")))
    assert picture.size == (298, 168)
    as_list = phone(COLOR_TOUCH).open(root.findtext("SoftKeyItem/URL"))
    assert page(as_list).tag == "CiscoIPPhoneMenu" and names(page(as_list)) == ["Kitchen", "Nowhere", "Garden"]
    assert as_list.headers["expires"] == "Sat, 01 Jan 2000 00:00:00 GMT"  # "Exit" goes back to the picture


@pytest.mark.parametrize("name, size", [(CORDLESS, (176, 140)), (LARGE, (559, 265)), (GRAY, (298, 144))])
def test_a_picture_menu_without_a_finger_has_numbers_and_a_list(phone, house, name, size):
    root = page(phone(name).open(house["plan"]))
    assert root.tag == "CiscoIPPhoneImageFile" and not names(root)
    numbered = png(phone(name).open(root.findtext("URL")))
    plain = pictures.for_phone(image_file((300, 200)), models.of(dict((p[0], p[2]) for p in PHONES)[name]), size)
    assert numbered.size == size and numbered.tobytes() != Image.open(io.BytesIO(plain)).tobytes()
    assert names(page(phone(name).open(root.findtext("SoftKeyItem/URL")))) == ["Kitchen", "Nowhere", "Garden"]


def test_a_model_without_pictures_has_lists_and_texts(phone, house):
    assert page(phone(TEXT_ONLY).open(house["house"])).tag == "CiscoIPPhoneIconFileMenu"
    assert page(phone(TEXT_ONLY).open(house["plan"])).tag == "CiscoIPPhoneMenu"
    root = page(phone(TEXT_ONLY).open(house["garden"]))
    assert root.tag == "CiscoIPPhoneText" and root.findtext("Text") == "Este teléfono no muestra imágenes."
    assert phone(TEXT_ONLY).open(house["garden"].replace("service", "picture/service")).status_code == 404


def test_the_weather(phone, house, meteo):
    answer = phone(COLOR_TOUCH).open(house["weather"])
    root = page(answer)
    assert root.tag == "CiscoIPPhoneImageFile" and root.findtext("Prompt").startswith("Open-Meteo.com, ")
    assert keys(root) == [("Graphe", "1"), ("Vent", "2"), ("Quitter", "3"), ("Sat.", "4")] and "expires" in answer.headers
    assert answer.headers["refresh"] == f"900; url=http://testserver/ui/phone/{house['weather']}?name={COLOR_TOUCH}"
    assert png(phone(COLOR_TOUCH).open(root.findtext("URL"))).size == (298, 168)
    root = page(phone(TEXT_ONLY).open(house["weather"]))
    assert keys(root) == [("Horas", "1"), ("Viento", "2"), ("Salir", "3")]
    assert root.findtext("Text").splitlines() == [
        "Ahora: 7°C (-4/9°C), Nubes y claros", "jue: 2/11°C, Lluvia", "vie: -12/-3°C, Nieve", "sáb: 14/28°C, Tormenta"]
    assert len(meteo.asked) == 1  # one forecast for all the phones
    host, _path, params = meteo.asked[0]
    assert host == "api.open-meteo.com" and not any(name in str(params) for name in EVERY_PHONE)


def test_every_page_of_the_weather_opens_from_every_other_one(phone, house, meteo):
    screen, home = phone(COLOR_TOUCH), house["weather"]
    names = {"": "Météo", "hours": "Graphe", "wind": "Vent"}
    row = {"": ["Graphe", "Vent", "Quitter", "Sat."], "hours": ["Météo", "Vent", "Quitter", "Sat."],
           "wind": ["Graphe", "Météo", "Quitter", "Sat."]}
    drawings = {}
    for view, softkeys in row.items():
        address = f"http://testserver/ui/phone/{home}?name={COLOR_TOUCH}" + (f"&view={view}" if view else "")
        answer = screen.open(address)
        root = page(answer)
        assert keys(root) == [(name, str(place)) for place, name in enumerate(softkeys, start=1)]
        assert answer.headers["refresh"] == f"900; url={address}"  # the phone asks again for the page that it shows
        picture = screen.open(root.findtext("URL"))
        assert png(picture).size == (298, 168)
        drawings[view] = picture.content
        opens = {other: links(root)[name] for other, name in names.items() if other != view}
        assert all(url.partition(COLOR_TOUCH)[2] == (f"&view={other}" if other else "") for other, url in opens.items())
        assert links(root)["Sat."].endswith("&view=satellite") and links(root)["Quitter"] == "SoftKey:Exit"
    assert len(set(drawings.values())) == 3 and len(meteo.asked) == 1
    # The satellite leads back to the first page.
    root = page(screen.open(f"{home}?name={COLOR_TOUCH}&view=satellite"))
    assert keys(root) == [("Avant", "1"), ("Actual.", "2"), ("Météo", "3"), ("Zoom -", "4"), ("Zoom +", "5")]
    assert links(root)["Météo"] == f"http://testserver/ui/phone/{home}?name={COLOR_TOUCH}"


def test_the_hours_and_the_wind_without_pictures(phone, house, state):
    screen, home = phone(TEXT_ONLY), house["weather"]
    root = page(screen.open(links(page(screen.open(home)))["Horas"]))
    assert root.tag == "CiscoIPPhoneText" and keys(root) == [("Tiempo", "1"), ("Viento", "2"), ("Salir", "3")]
    lines = root.findtext("Text").splitlines()
    # Now (it is 14h), then every three hours. The rain is the one that falls until the next line.
    assert lines[:4] == ["mié 14h: 6°C", "mié 15h: 5°C", "mié 18h: 3°C, Lluvia, nieve 2,7 mm", "mié 21h: 2°C, Lluvia, nieve 6,2 mm"]
    assert lines[4].startswith("jue 0h: ") and lines[4].endswith("°C, Lluvia, nieve 2,7 mm") and "mm" not in lines[5]
    assert len(lines) == 17 and root.findtext("Prompt").startswith("Open-Meteo.com, ")
    root = page(screen.open(links(root)["Viento"]))
    assert keys(root) == [("Horas", "1"), ("Tiempo", "2"), ("Salir", "3")]
    assert root.findtext("Text").splitlines()[:3] == ["mié 14h: 12 km/h, Rachas 30", "mié 15h: 13 km/h, Rachas 32",
                                                      "mié 18h: 16 km/h, Rachas 38"]


def hours(first, temperatures, rain):
    """A forecast from this hour on: the last temperature stays, and it is dry after the last rain."""
    count = weather.HOURS
    temperatures, rain = temperatures + temperatures[-1:] * count, rain + [0.0] * count
    start = datetime(2026, 12, 30, first)
    return weather.Forecast(datetime.now(UTC), 8, "cloudy", True, (), hours=tuple(
        weather.Hour(start + timedelta(hours=i), True, temperatures[i], rain[i], 10.0, 20.0) for i in range(count)))


@pytest.mark.parametrize("first", range(24))
def test_no_rain_is_forgotten(first):
    """Whatever the hour is now, each hour of rain is on one line, and on one only: but the first one, that fell before now."""
    for wet in range(weather.HOURS):
        lines = hour_lines(hours(first, [8.0], [0.0] * wet + [4.0]), TEXTS["en"])
        assert sum("Rain 4 mm" in line for line in lines) == (1 if wet else 0), (wet, lines)
        assert lines[0].startswith(f"Wed {first}h: 8°C") and len(lines) in (16, 17)


@pytest.mark.parametrize("temperatures, rain, line", [
    ([8.0], [0, 4, 4], "Wed 15h: 8°C, Rain 8 mm"),
    ([4.0, 2.0, 0.0, -2.0], [0, 1.5, 1.5, 1.5], "Wed 15h: 4°C, Rain, snow 4.5 mm"),
    ([4.0, 4.0, 4.0, -2.0], [0, 1.5], "Wed 15h: 4°C, Rain 1.5 mm"),  # it freezes when it is dry
    ([2.0, 4.0], [0, 1.5], "Wed 15h: 2°C, Rain 1.5 mm"),
    ([4.0, None, 4.0], [0, 1.5], "Wed 15h: 4°C, Rain, snow 1.5 mm")])
def test_rain_or_snow(temperatures, rain, line):
    assert hour_lines(hours(15, temperatures, rain), TEXTS["en"])[0] == line


def test_what_open_meteo_does_not_know_is_left_out(phone, house, state, meteo):
    answer = meteo.__call__

    def without(request):
        said = answer(request).json()
        for key in ("temperature_2m", "precipitation", "wind_speed_10m", "wind_gusts_10m"):
            said["hourly"][key] = [None if key in ("wind_speed_10m", "wind_gusts_10m") or i < 5 else v
                                   for i, v in enumerate(said["hourly"][key])]
        return httpx.Response(200, json=said)

    state.weather._transport = httpx.MockTransport(without)
    lines = page(phone(TEXT_ONLY).open(f"{house['weather']}?name={TEXT_ONLY}&view=hours")).findtext("Text").splitlines()
    assert lines[0] == "mié 18h: Lluvia, nieve 2,7 mm" and lines[1] == "mié 21h: 2°C, Lluvia, nieve 6,2 mm"
    root = page(phone(TEXT_ONLY).open(f"{house['weather']}?name={TEXT_ONLY}&view=wind"))
    assert root.findtext("Text") == TEXTS["es"]["no_weather"]


FAMILIES = [(name, model) for model in models.MODELS for name in model.names]


@pytest.mark.parametrize("name, model", FAMILIES, ids=[name for name, _model in FAMILIES])
def test_the_weather_on_every_model(phone, state, house, name, model):
    """Every page of the weather is one softkey away from every other one, at a place that never changes; four softkeys at most, but
    on the satellite; and each page has the form that the model shows."""
    phones = state.phones.phones
    phones[COLOR_TOUCH] = dataclasses.replace(phones[COLOR_TOUCH], model=name if "Communicator" in name else f"Cisco {name}", locale="de_DE")
    screen, first = phone(COLOR_TOUCH), f"http://testserver/ui/phone/{house['weather']}?name={COLOR_TOUCH}"
    expected = {"", "hours", "wind", *(["satellite"] if model.pictures else [])}
    waiting, seen, places = [first], {}, {}
    while waiting:
        address = waiting.pop()
        view = address.partition("&view=")[2].partition("&")[0]
        if view in seen:
            continue
        root = page(screen.open(address))
        assert root.tag == ("CiscoIPPhoneImageFile" if model.pictures else "CiscoIPPhoneText")
        assert all(len(key) <= xml.LONGEST_KEY for key, _place in keys(root)), keys(root)
        numbers = [int(place) for _key, place in keys(root)]
        assert numbers == sorted(set(numbers)) and max(numbers) <= (5 if view == "satellite" else 4)
        assert root.find("Prompt") is None if model.one_line else root.findtext("Prompt")
        if model.pictures:
            assert png(screen.open(root.findtext("URL"))).size == model.size
        else:
            assert "picture" not in ET.tostring(root, "unicode") and len(root.findtext("Text")) < xml.LONGEST_TEXT
        opens = {url.partition("&view=")[2].partition("&")[0]: place for (_key, place), url in zip(keys(root), links(root).values(), strict=True)
                 if url.startswith("http")}
        if view != "satellite":
            assert set(opens) == expected - {view}, view
            for other, place in opens.items():
                if other:  # the first page has the place of the page that is shown
                    assert places.setdefault(other, place) == place
        else:
            assert opens[""] == "3"
        seen[view] = root
        waiting += [url for url in links(root).values() if url.startswith("http")]
    assert set(seen) == expected


def test_only_the_pages_that_are_ticked(phone, state, meteo, eumetsat):
    """Each choice of pages, on a phone of each kind: they lead to one another, and an address of another page gives nothing of it."""
    every = [view.key for view in VIEWS]
    for number, chosen in enumerate(some for count in range(1, 5) for some in itertools.combinations(every, count)):
        meteo.asked.clear()
        eumetsat.asked.clear()
        city = {**LYON, "latitude": 40.0 + number}  # of its own: nothing is known of it yet
        id = state.store.save_service(weather_service(" ".join(chosen), *chosen, city=city), "bjones")
        state.store.allow(f"service:{id}", EVERY_PHONE)
        for name in (COLOR_TOUCH, CORDLESS, TEXT_ONLY):
            screen, shown = phone(name), [view for view in chosen if name != TEXT_ONLY or view != "satellite"]
            address = f"service/{id}?name={name}"
            first = page(screen.open(address))
            if not shown:
                assert first.findtext("Text") == "Este teléfono no muestra imágenes." and keys(first) == [("Salir", "1")]
                continue
            assert len(shown) > 1 or [url for url in links(first).values() if url.startswith("http") and "view=" in url] == []
            for view in every:
                root = page(screen.open(f"{address}&view={view}"))
                if view not in shown:
                    assert ET.tostring(root) == ET.tostring(first), (chosen, view)
                    assert screen.open(f"picture/{address}&view={view}&at=202612301210").status_code == 404
                found = {url.partition("&view=")[2].partition("&")[0] or shown[0] for url in links(root).values() if url.startswith("http")}
                assert found <= set(shown), (chosen, view, found)
                if view in shown and view != "satellite":
                    assert found == set(shown) - {view}, (chosen, view, found)
                    assert ("SoftKey:Exit" in links(root).values()) and len(keys(root)) == len(shown)
                elif view in shown:  # on the satellite: the first page, or "Exit" when there is no other one
                    assert (shown[0] == "satellite") == ("SoftKey:Exit" in links(root).values())
        # Nothing is asked for a page that is not ticked, even when a phone has its address.
        assert bool(eumetsat.asked) == ("satellite" in chosen) and bool(meteo.asked) == (chosen != ("satellite",)), chosen


def test_the_weather_on_the_whole_width(phone, state):
    id = state.store.save_service(weather_service("Wide", wide=True), "bjones")
    state.store.allow(f"service:{id}", EVERY_PHONE)
    for name, size, wide in ((COLOR_TOUCH, (320, 168), "Wide"), (GRAY, (320, 144), "Wide"), (CORDLESS, (176, 140), None)):
        for view in VIEWS:
            root = page(phone(name).open(f"service/{id}?name={name}&view={view.key}"))
            assert root.get("WindowMode") == wide and png(phone(name).open(root.findtext("URL"))).size == size


def test_the_scale_is_the_one_of_the_distance_shown(phone, house, state, monkeypatch):
    drawn, draws = [], pictures.satellite
    monkeypatch.setattr(pictures, "satellite", lambda *given: drawn.append(given) or draws(*given))
    for name in (COLOR_TOUCH, CORDLESS, LARGE):
        screen, model = phone(name), models.of(state.phones.phones[name].model)
        shown = {}
        for around in DISTANCES:
            root = page(screen.open(f"{house['weather']}?name={name}&view=satellite&around={around}"))
            png(screen.open(root.findtext("URL")))
            scale, size = drawn[-1][4], drawn[-1][6]
            assert scale == Map.of(place(LYON), around, size).scale and size == model.size
            shown[around] = scale
        assert len(set(shown.values())) == len(DISTANCES)
        assert shown[DISTANCES[0]][0] < shown[DISTANCES[-1]][0]


def test_a_page_of_the_satellite_that_a_phone_has_when_another_page_is_ticked(phone, clouds, state):
    """Its softkeys still go back in time and zoom."""
    root = page(phone(COLOR_TOUCH).open(clouds))
    state.store.save_service(dataclasses.replace(state.store.catalog().services[int(clouds.partition("/")[2])],
                                                 fields=weather_service("Clouds").fields), "bjones")
    held = {name: url for name, url in links(root).items() if url.startswith("http")}
    assert set(held) == {"Avant", "Zoom -", "Zoom +"} and not any("view=" in url for url in held.values())
    for name, url in held.items():
        assert "view=satellite" in page(phone(COLOR_TOUCH).open(url)).findtext("URL"), name


@pytest.fixture
def clouds(state):
    """What was a service of its own: the satellite alone."""
    id = state.store.save_service(weather_service("Clouds", "satellite"), "bjones")
    state.store.allow(f"service:{id}", EVERY_PHONE)
    return f"service/{id}"


def test_the_satellite_goes_back_and_forth_in_time(phone, clouds, eumetsat):
    screen = phone(COLOR_TOUCH)

    def look(address):
        answer = screen.open(address)
        root = page(answer)
        assert root.tag == "CiscoIPPhoneImageFile" and "expires" in answer.headers
        assert png(screen.open(root.findtext("URL"))).size == (298, 168)
        links = {key.findtext("Name"): key.findtext("URL") for key in root.iter("SoftKeyItem")}
        return root.findtext("Prompt"), keys(root), links, answer.headers["refresh"]

    refresh = f"600; url=http://testserver/ui/phone/{clouds}?name={COLOR_TOUCH}"
    prompt, names, links, again = look(clouds)
    assert prompt.startswith("EUMETSAT / NASA, ") and prompt.endswith(":10") and again == refresh
    assert names == [("Avant", "1"), ("Actual.", "2"), ("Quitter", "3"), ("Zoom -", "4"), ("Zoom +", "5")]
    prompt, names, links, again = look(links["Avant"])
    assert prompt.endswith(":30") and names[:3] == [("Avant", "1"), ("Après", "2"), ("Quitter", "3")]
    assert again == refresh  # an old picture gives way to the last one
    # The zoom stays at the same time, and the time at the same zoom.
    prompt, names, links, again = look(links["Zoom +"])
    assert prompt.endswith(":30") and again == f"{refresh}&around=250"
    prompt, names, links, again = look(links["Zoom +"])
    assert ("Zoom +", "5") not in names and ("Zoom -", "4") in names and again == f"{refresh}&around=125"
    assert "at=" not in links["Après"]  # the last one, also when there is a newer one a few minutes later
    prompt, names, links, again = look(links["Après"])
    assert prompt.endswith(":10") and ("Actual.", "2") in names and again == f"{refresh}&around=125"
    links = look(look(links["Avant"])[2]["Avant"])[2]
    assert "at=202612301130" in links["Après"]
    assert not any(name in str(eumetsat.asked) for name in (*EVERY_PHONE, "Lyon", "45.7", "4.8"))


def test_the_zoom_of_the_last_picture_shows_the_last_one(phone, clouds):
    root = page(phone(LARGE).open(clouds))
    links = {key.findtext("Name"): key.findtext("URL") for key in root.iter("SoftKeyItem")}
    assert "at=" not in links["Zoom -"] and "at=" in links["Früher"]
    root = page(phone(LARGE).open(f"{clouds}?name={LARGE}&around=2000"))
    assert [name for name, _position in keys(root)] == ["Früher", "Aktual.", "Beenden", "Zoom +"]


def test_what_a_phone_may_not_ask_of_the_satellite(phone, clouds, eumetsat):
    """An address that PSM never gave asks nothing more of EUMETSAT."""
    screen = phone(COLOR_TOUCH)
    for more in ("around=1", "around=99999", "at=209912312359", "at=202612301152", "at=abc", "at=202699999999", "at=0"):
        assert page(screen.open(f"{clouds}?name={COLOR_TOUCH}&{more}")).findtext("Prompt").endswith(":10"), more
        assert screen.open(f"picture/{clouds}?name={COLOR_TOUCH}&{more}").status_code == 404
    assert set(eumetsat.maps) == {"12:10", "11:30"} and len(eumetsat.asked) == 4


def test_the_satellite_alone_without_pictures(phone, clouds, eumetsat):
    root = page(phone(TEXT_ONLY).open(clouds))
    assert root.tag == "CiscoIPPhoneText" and root.findtext("Text") == "Este teléfono no muestra imágenes." and not eumetsat.asked


def test_the_satellite_that_nobody_gives(phone, clouds, house, eumetsat):
    eumetsat.down = True
    answer = phone(COLOR_TOUCH).open(f"{clouds}?name={COLOR_TOUCH}&around=250")
    root = page(answer)
    assert root.tag == "CiscoIPPhoneText" and "satellite" in root.findtext("Text") and root.findtext("Title") == "Clouds"
    assert answer.headers["refresh"] == f"600; url=http://testserver/ui/phone/{clouds}?name={COLOR_TOUCH}&around=250"
    assert links(root) == {"Quitter": "SoftKey:Exit"}
    # The other pages of the weather stay within reach.
    answer = phone(COLOR_TOUCH).open(f"{house['weather']}?name={COLOR_TOUCH}&view=satellite&around=250")
    root = page(answer)
    assert keys(root) == [("Météo", "3")] and page(phone(COLOR_TOUCH).open(links(root)["Météo"])).tag == "CiscoIPPhoneImageFile"
    assert answer.headers["refresh"].endswith(f"?name={COLOR_TOUCH}&view=satellite&around=250")


def test_the_weather_that_nobody_gives(phone, house, meteo):
    meteo.down = True
    answer = phone(COLOR_TOUCH).open(house["weather"])
    root = page(answer)
    assert root.tag == "CiscoIPPhoneText" and "météo" in root.findtext("Text") and root.findtext("Title") == "Weather"
    # The phone asks again by itself: a phone that shows the weather all day long comes back to it.
    assert answer.headers["refresh"] == f"900; url=http://testserver/ui/phone/{house['weather']}?name={COLOR_TOUCH}"
    # The satellite is there: its softkey too.
    assert keys(root) == [("Graphe", "1"), ("Vent", "2"), ("Quitter", "3"), ("Sat.", "4")]
    assert page(phone(COLOR_TOUCH).open(links(root)["Sat."])).tag == "CiscoIPPhoneImageFile"


def test_a_phone_that_cucm_does_not_place_yet_asks_again(phone, state, house, monkeypatch):
    async def no_data(name, address):
        return Verdict.NO_DATA

    monkeypatch.setattr(state.phones, "verify", no_data)
    answer = phone(LARGE).open(house["weather"])
    assert page(answer).findtext("Title") == "Nicht verfügbar" and answer.headers["refresh"].endswith(f"?name={LARGE}")
    # It asks for the same page: the list of a menu on a picture, not the picture.
    answer = phone(CORDLESS).open(f"{house['plan']}?name={CORDLESS}&list=1")
    assert answer.headers["refresh"].endswith(f"?name={CORDLESS}&list=1")
    answer = phone(LARGE).open(f"{house['weather']}?name={LARGE}&view=wind&other=1")
    assert answer.headers["refresh"].endswith(f"?name={LARGE}&view=wind")


def test_the_weather_on_a_phone_that_shows_one_line_only(phone, fake, house, state):
    """The 6900 show the line at the bottom in the place of the title."""
    phones = state.phones.phones
    phones[TEXT_ONLY] = dataclasses.replace(phones[TEXT_ONLY], model="Cisco 6941", locale="fr_FR")
    root = page(phone(TEXT_ONLY).open(house["weather"]))
    assert root.findtext("Title") == "Weather" and root.find("Prompt") is None
    lines = root.findtext("Text").splitlines()
    assert lines[0] == "Actuel : 7°C (-4/9°C), Éclaircies" and lines[-1].startswith("Open-Meteo.com, ") and len(lines) == 5


def test_the_letters_that_a_phone_does_not_have(phone, house):
    assert page(phone(COLOR_TOUCH).open(house["text"])).findtext("Text") == "Été <1>\nligne 2 - oeuf"
    assert page(phone(LARGE).open(house["text"])).findtext("Text") == "Été <1>\nligne 2 – œuf"


def test_a_picture_on_the_whole_width(phone, house):
    for name, size, wide in ((COLOR_TOUCH, (320, 168), "Wide"), (GRAY, (320, 144), "Wide"), (LARGE, (559, 265), None)):
        root = page(phone(name).open(house["garden"]))
        assert root.get("WindowMode") == wide and png(phone(name).open(root.findtext("URL"))).size == size


def test_a_menu_that_is_too_long_for_icons_and_an_empty_one(phone, state, house):
    ref = house["text"].replace("/", ":")
    long = state.store.save_menu(Menu(name="Long", kind="icons", entries=(Entry("x", ref, "lamp"),) * 40), "bjones")
    empty = state.store.save_menu(Menu(name="Empty"), "bjones")
    state.store.set_phone(COLOR_TOUCH, [f"menu:{long}", f"menu:{empty}"])
    root = page(phone(COLOR_TOUCH).open(f"menu/{long}"))
    assert root.tag == "CiscoIPPhoneMenu" and len(names(root)) == 40
    assert page(phone(COLOR_TOUCH).open(f"menu/{empty}")).findtext("Text") == "Ce menu est vide."


# ----- who may open what ----------------------------------------------------------------------------------------------


def denied(answer):
    return page(answer).findtext("Title") in {words["denied_title"] for words in TEXTS.values()}


def test_only_the_phone_itself_and_only_what_was_chosen(phone, state, house, caplog):
    caplog.set_level(logging.WARNING)
    assert denied(phone(COLOR_TOUCH, "192.0.2.99").open(house["house"]))  # another device with the phone's name
    assert denied(phone(COLOR_TOUCH, ADDRESS[LARGE]).open(house["house"]))  # another phone
    assert denied(phone("SEP00005E0053FF", "192.0.2.21").open(house["house"]))  # a phone that CUCM does not have
    assert denied(phone("CSFBJONES", "192.0.2.21").open(house["house"]))
    assert denied(phone(COLOR_TOUCH).open(f"{house['house']}?name="))
    assert COLOR_TOUCH in caplog.text and "192.0.2.99" in caplog.text
    state.store.set_phone(COLOR_TOUCH, [house["text"].replace("/", ":")])
    assert page(phone(COLOR_TOUCH).open(house["text"])).tag == "CiscoIPPhoneText" and denied(phone(COLOR_TOUCH).open(house["house"]))
    # The pictures have the same rules.
    for ref in (house["weather"], house["garden"], house["plan"]):
        assert phone(COLOR_TOUCH).open(f"picture/{ref}").status_code == 404
        assert phone(LARGE).open(f"picture/{ref}").status_code == 200
        assert phone(LARGE, "192.0.2.99").open(f"picture/{ref}").status_code == 404


def test_an_address_that_the_phone_writes_itself_counts_for_nothing(server, house):
    """Apache adds the real one after what the request already said."""
    answer = server.get(f"/phone/{house['house']}?name={COLOR_TOUCH}",
                        headers={"X-Forwarded-For": f"{ADDRESS[COLOR_TOUCH]}, 192.0.2.99", "X-Voice-Psm-Https": ""})
    assert denied(answer)


def test_what_was_deleted_says_so(phone, state, house):
    state.store.delete([house["text"].replace("/", ":")], "bjones")
    assert page(phone(COLOR_TOUCH).open(house["text"])).findtext("Title") == "Supprimé"
    assert names(page(phone(COLOR_TOUCH).open(house["house"]))) == ["Weather", "Rooms"]


def test_the_language_of_a_phone(phone, house):
    assert page(phone(CORDLESS).open("menu/99")).findtext("Title") == "Deleted"
    assert page(phone(LARGE).open("menu/99")).findtext("Title") == "Gelöscht"
    assert page(phone(GRAY).open("menu/99")).findtext("Title") == "Deleted"  # it_IT: the language of the page Settings


def test_no_other_address_answers(server):
    for path in ("/phone/", "/phone/other/1", "/phone/icon/other", "/phone/menu/x", "/phone/picture/icon/1",
                 f"/phone/menu/{'9' * 5000}", f"/phone/picture/menu/{'9' * 5000}"):
        assert server.get(path, headers={"X-Forwarded-For": ADDRESS[COLOR_TOUCH]}).status_code == 404, path


def test_nobody_writes_a_line_of_the_log(server, caplog):
    caplog.set_level(logging.INFO)
    for path in ("/phone/picture/x%0Abjones deleted menu:1/1", "/phone/x%0Abjones deleted menu:1/1",
                 "/phone/menu/1?name=x%0Abjones deleted menu:1"):
        server.get(path)
    assert not any("\n" in record.getMessage() for record in caplog.records if record.name.startswith("voicepsm"))


# ----- the parts ------------------------------------------------------------------------------------------------------


def test_the_languages_are_complete():
    for language in LANGUAGES:
        words = TEXTS[language]
        assert words.keys() == TEXTS["en"].keys() and len(words["days"]) == 7 and set(KINDS.values()) <= words.keys()
        softkeys = {"list", "update", "exit", "earlier", "later", "closer", "wider"} | {
            word for view in VIEWS for word in (view.softkey, view.as_text) if word}
        assert all(0 < len(words[key]) <= xml.LONGEST_KEY for key in softkeys)
        pages = [[words[word] for word in kind if word] for kind in zip(*((v.softkey, v.as_text) for v in VIEWS), strict=True)]
        assert all(len({*names, words["exit"]}) == len(names) + 1 for names in pages)  # two softkeys never have the same name
        assert all(len(words[key]) <= xml.LONGEST_TITLE for key in words if key.endswith("_title") or key == "touch")
        "".join(str(text) for text in words.values()).encode("latin-1")


def test_the_models():
    assert models.of("Cisco 7925G-EX").size == (176, 140) and models.of("Cisco IP Communicator").touch
    assert models.of("Cisco 8865NR").size == (559, 265) and models.of("Cisco 1234") is models.UNKNOWN
    assert not models.of("Third-party SIP Device (Basic)").pictures
    for model in models.MODELS:
        assert not (model.pictures or model.touch) or model.size, model.names
        assert model.pictures or not model.touch
        assert model.wide is None or model.pictures


def test_what_a_phone_may_not_receive():
    assert xml.text("a" * 40, "", "x\x00\x07y\r\n<&>\"'").endswith(
        f"<Title>{'a' * 32}</Title><Text>xy\n&lt;&amp;&gt;&quot;&apos;</Text></CiscoIPPhoneText>")
    with pytest.raises(ValueError):
        xml.menu("a", "", [xml.Item("x", "http://" + "x" * 256)])
    assert xml.latin("Œuf à 2 € – Łódź 日") == "OEuf à 2 EUR - Lódz ?"
    assert xml.latin("Rendez\u2011vous\u200b \u2212 5 \ufeffok ☀\ufe0f") == "Rendez-vous - 5 ok ?"
    assert "<Text>Monday 8:00\nTuesday 9:00</Text>" in xml.text("a", "", "Monday\t8:00\nTuesday\t9:00\ufffe")


def test_the_letters_of_each_model():
    """The guide 9.1(1), "Accept-Charset": some models show the letters of their locale."""
    assert not models.latin_only("Cisco 7970", "ru_RU") and models.latin_only("Cisco 7970", "fr_FR")
    assert models.latin_only("Cisco 7970", "") and not models.latin_only("Cisco 7960", "ru_RU")
    assert models.latin_only("Cisco 7975", "ru_RU") and not models.latin_only("Cisco 8845", "fr_FR")
