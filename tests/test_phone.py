"""What the phones receive: the right form for each model, in their language, and nothing for the others."""

import dataclasses
import io
import logging
import xml.etree.ElementTree as ET

import pytest
from conftest import ADDRESS, COLOR_TOUCH, CORDLESS, GRAY, LARGE, LYON, PHONES, TEXT_ONLY, image_file
from PIL import Image
from voiceapps_client.phones import Verdict

from voicepsm import models, pictures
from voicepsm.phone import xml
from voicepsm.phone.texts import LANGUAGES, TEXTS
from voicepsm.store import Entry, Menu, Service
from voicepsm.weather import KINDS, Place

EVERY_PHONE = [phone[0] for phone in PHONES]
PLACE = Place(LYON["id"], "Lyon", LYON["admin1"], "France", LYON["latitude"], LYON["longitude"])


@pytest.fixture
def house(state):
    """A menu with icons (House) that opens the weather, a text, a plan of the rooms and the picture of the garden."""
    store = state.store
    weather = store.save_service(Service(name="Weather", template="weather", fields={"city": "Lyon", "place": PLACE.dump()}), "bjones")
    text = store.save_service(Service(name="Message", template="text", fields={"text": "Été <1>\nligne 2 – œuf"}), "bjones")
    garden = store.save_service(Service(name="Garden", template="picture", fields={"wide": True, "text": ""}), "bjones",
                                pictures.take("garden.jpg", image_file((640, 480), kind="JPEG")))
    plan = store.save_menu(Menu(name="Plan", kind="picture", entries=(
        Entry("Kitchen", f"service:{text}", zone=(0, 0, 100, 100)), Entry("Nowhere", f"service:{text}"),
        Entry("Garden", f"service:{garden}", zone=(150, 0, 300, 200)))), "bjones", pictures.take("plan.png", image_file((300, 200))))
    house = store.save_menu(Menu(name="House", title="Maison", kind="icons", entries=(
        Entry("", f"service:{weather}", "weather"), Entry("Note & more", f"service:{text}"),
        Entry("Rooms", f"menu:{plan}", "menu"))), "bjones")
    store.allow(f"menu:{house}", EVERY_PHONE)
    return {"weather": f"service/{weather}", "text": f"service/{text}", "garden": f"service/{garden}", "plan": f"menu/{plan}",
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
    assert keys(root) == [("Graphe", "1"), ("Actual.", "2"), ("Quitter", "3")] and "expires" in answer.headers
    assert answer.headers["refresh"] == f"900; url=http://testserver/ui/phone/{house['weather']}?name={COLOR_TOUCH}"
    assert png(phone(COLOR_TOUCH).open(root.findtext("URL"))).size == (298, 168)
    root = page(phone(TEXT_ONLY).open(house["weather"]))
    assert root.findtext("Text").splitlines() == [
        "Ahora: 7°C (-4/9°C), Nubes y claros", "jue: 2/11°C, Lluvia", "vie: -12/-3°C, Nieve", "sáb: 14/28°C, Tormenta"]
    assert len(meteo.asked) == 1  # one forecast for all the phones
    host, _path, params = meteo.asked[0]
    assert host == "api.open-meteo.com" and not any(name in str(params) for name in EVERY_PHONE)


def test_the_first_softkey_goes_round_the_weather_and_its_graphs(phone, house, meteo):
    screen, seen, address = phone(COLOR_TOUCH), [], house["weather"]
    for _ in range(4):
        answer = screen.open(address)
        root = page(answer)
        address = root.findtext("SoftKeyItem/URL")
        picture = screen.open(root.findtext("URL"))
        assert png(picture).size == (298, 168)
        seen.append((root.findtext("SoftKeyItem/Name"), answer.headers["refresh"].partition(COLOR_TOUCH)[2], picture.content))
    assert [one[:2] for one in seen] == [("Graphe", ""), ("Vent", "&view=hours"), ("Météo", "&view=wind"), ("Graphe", "")]
    assert len({one[2] for one in seen}) == 3 and seen[0] == seen[3] and len(meteo.asked) == 1
    # A view that is not known is the weather; the models without pictures have no graph.
    assert keys(page(screen.open(f"{house['weather']}?name={COLOR_TOUCH}&view=other")))[0] == ("Graphe", "1")
    answer = phone(TEXT_ONLY).open(f"{house['weather']}?name={TEXT_ONLY}&view=wind")
    assert keys(page(answer)) == [("Actual.", "1"), ("Salir", "3")] and answer.headers["refresh"].endswith(TEXT_ONLY)


@pytest.fixture
def clouds(state):
    store = state.store
    id = store.save_service(Service(name="Clouds", template="satellite", fields={
        "city": "Lyon", "place": PLACE.dump(), "around": "500", "wide": False}), "bjones")
    store.allow(f"service:{id}", EVERY_PHONE)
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


def test_the_satellite_on_the_other_models(phone, clouds, eumetsat, state):
    store = state.store
    root = page(phone(TEXT_ONLY).open(clouds))
    assert root.tag == "CiscoIPPhoneText" and root.findtext("Text") == "Este teléfono no muestra imágenes." and not eumetsat.asked
    service = store.catalog().get(clouds.replace("/", ":"))
    store.save_service(dataclasses.replace(service, fields={**service.fields, "wide": True}), "bjones")
    for name, size, wide in ((COLOR_TOUCH, (320, 168), "Wide"), (GRAY, (320, 144), "Wide"), (CORDLESS, (176, 140), None)):
        root = page(phone(name).open(clouds))
        assert root.get("WindowMode") == wide and png(phone(name).open(root.findtext("URL"))).size == size


def test_the_satellite_that_nobody_gives(phone, clouds, eumetsat):
    eumetsat.down = True
    answer = phone(COLOR_TOUCH).open(f"{clouds}?name={COLOR_TOUCH}&around=250")
    root = page(answer)
    assert root.tag == "CiscoIPPhoneText" and "satellite" in root.findtext("Text") and root.findtext("Title") == "Clouds"
    assert answer.headers["refresh"] == f"600; url=http://testserver/ui/phone/{clouds}?name={COLOR_TOUCH}&around=250"


def test_the_weather_that_nobody_gives(phone, house, meteo):
    meteo.down = True
    answer = phone(COLOR_TOUCH).open(house["weather"])
    root = page(answer)
    assert root.tag == "CiscoIPPhoneText" and "météo" in root.findtext("Text") and root.findtext("Title") == "Weather"
    # The phone asks again by itself: a phone that shows the weather all day long comes back to it.
    assert answer.headers["refresh"] == f"900; url=http://testserver/ui/phone/{house['weather']}?name={COLOR_TOUCH}"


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
        assert all(len(words[key]) <= xml.LONGEST_KEY for key in ("list", "update", "exit"))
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
