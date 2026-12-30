"""The administrators' pages, as a browser behind Apache sees them."""

from urllib.parse import urlsplit

import pytest
from conftest import (
    COLOR_TOUCH,
    CORDLESS,
    LARGE,
    LYON,
    ORIGIN,
    PARIS,
    PARIS_TEXAS,
    PHONES,
    SITE,
    image_file,
    place,
    upload,
    weather_service,
)
from voiceapps_client.reading import read

from voicepsm.store import Entry, Menu
from voicepsm.templates import VIEWS
from voicepsm.web.menus import in_order

PAGES = ("/ui/about", "/ui/settings", "/ui/menus", "/ui/menus/new", "/ui/services", "/ui/services/new", "/ui/phones",
         f"/ui/phones/{COLOR_TOUCH}", "/ui/models")


def add_service(browser, name, **typed):
    """A new service of the template Text, through the pages. Returns its id."""
    page = read(browser.get("/ui/services/new")).press(browser, "Next", template="text")
    assert page.title == "Service Configuration" and page.toolbar == ["Save"]
    answer = page.press(browser, "Save", headers=ORIGIN, **{"name": name, "text": "Hello", **typed})
    assert answer.status_code == 303, answer.status
    return last_id(browser, "services")


def last_id(browser, kind):
    return max(int(a.attrs["href"].rpartition("/")[2]) for a in read(browser.get(f"/ui/{kind}")).root.all("a", class_="cuesTextLink"))


def add_menu(browser, name, **typed):
    answer = read(browser.get("/ui/menus/new")).press(browser, "Save", headers=ORIGIN, name=name, **typed)
    assert answer.status_code == 303, answer.status
    return last_id(browser, "menus")


def test_without_a_session_every_page_leads_to_the_login_page(server):
    for path in PAGES:
        page = server.get(path)
        assert (page.status_code, page.headers["location"]) == (303, f"{SITE}/?app=voice-psm")


def test_nothing_is_shown_over_plain_http(browser):
    assert browser.get("/ui/about", headers={"X-Voice-Psm-Https": ""}).status_code == 403


def test_every_page_opens(browser):
    for path in PAGES:
        assert browser.get(path).status_code == 200, path
    about = browser.get("/ui/about")
    page = read(about)
    assert list(page.menus) == ["System", "Services", "Device", "Help"]
    assert [word for word, _to in page.menus["Services"]] == ["Menus", "Services"]
    assert "Menus: none yet" in about.text and "Open-Meteo.com" in about.text and f"Phones: {len(PHONES)} in CUCM" in about.text


def test_a_text_service_from_its_template_to_its_deletion(browser, state):
    new = read(browser.get("/ui/services/new?template=text"))
    answer = new.press(browser, "Save", headers=ORIGIN, name="Message", text="First line\r\n\r\nFirst line")
    assert answer.status_code == 303
    id = 1
    page = read(browser.get(f"/ui/services/{id}"))
    assert page.status == [("info", "Add successful")] and page.toolbar == ["Save", "Delete", "Copy", "Add New"]
    assert page.values["Text"] == "First line\n\nFirst line"  # the same lines, the empty one too
    assert page.values["For a Key or a CUCM Service"] == f"http://testserver/ui/phone/service/{id}?name=#DEVICENAME#"
    assert page.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert read(browser.get(f"/ui/services/{id}")).status == [("info", "No changes were specified")]
    question = read(browser.get(f"/ui/services/{id}")).press(browser, "Delete")
    assert "permanently delete this Service" in question.status[0][1] and question.values["Name"] == "Message"
    assert question.press(browser, "Delete", headers=ORIGIN).status_code == 303
    assert read(browser.get("/ui/services")).status == [("info", "Delete successful")]
    assert browser.get(f"/ui/services/{id}").status_code == 404 and not state.store.catalog().services
    assert add_service(browser, "Another") > id  # a number is never given again


def test_what_is_wrong_in_a_service_is_said(browser):
    add_service(browser, "Message")
    page = read(browser.get("/ui/services/new?template=text"))
    answer = page.press(browser, "Save", headers=ORIGIN, name="MESSAGE", text="x")
    assert answer.status_code == 409 and answer.problems["name"].startswith("Name - must be unique.") and answer.values["Text"] == "x"
    answer = read(browser.get("/ui/services/new?template=text")).press(browser, "Save", headers=ORIGIN)
    assert answer.status_code == 400 and set(answer.problems) == {"name", "text"} and answer.focus == "name"
    answer = answer.press(browser, "Save", headers=ORIGIN, name="Long", text="x" * 4001)
    assert "4000 characters at most" in answer.problems["text"]


def test_a_city_that_several_places_have(browser, state, meteo):
    page = read(browser.get("/ui/services/new?template=weather")).press(browser, "Save", headers=ORIGIN, name="Weather", city="Paris")
    assert page.status == [("warning", "Several places have this name: choose one, then click Save.")]
    assert page.values["Place"] == "Paris, Île-de-France, France" and not state.store.catalog().services
    assert page.press(browser, "Save", headers=ORIGIN, place="4717560", satellite="0").status_code == 303
    service = next(iter(state.store.catalog().services.values()))
    assert service.fields["place"]["region"] == "Texas"
    page = read(browser.get(f"/ui/services/{service.id}"))
    assert page.values["Place"].startswith("Paris, Texas, United States")
    # Saved again with the same city: the place stays, and nobody is asked.
    asked = len(meteo.asked)
    page.press(browser, "Save", headers=ORIGIN, about="Texas")
    assert state.store.catalog().services[service.id].fields == service.fields and len(meteo.asked) == asked
    # Another city, with one place: no question.
    read(browser.get(f"/ui/services/{service.id}")).press(browser, "Save", headers=ORIGIN, city="lyon")
    assert state.store.catalog().services[service.id].fields["place"]["name"] == "Lyon"


def test_the_pages_of_the_weather(browser, state, meteo):
    page = read(browser.get("/ui/services/new?template=weather"))
    assert list(page.groups) == ["Service Information", "Weather Settings", "Pages on the Phones", "Satellite Picture Settings"]
    ticks = {view.field.label: view.key for view in VIEWS}
    assert all(page.values[label] == "Yes" for label in ticks) and page.values["Whole Width of the Screen"] == "No"
    assert page.values["Distance around the City"].startswith("500 km")
    # None at all is refused.
    none = {"name": "Weather", "city": "Lyon", **dict.fromkeys(ticks.values(), "0")}
    answer = page.press(browser, "Save", headers=ORIGIN, **none)
    assert answer.status_code == 400 and answer.problems == {"days": "Choose at least one page of the phones."}
    assert not state.store.catalog().services
    assert answer.press(browser, "Save", headers=ORIGIN, **{**none, "wind": "1", "around": "1000"}).status_code == 303
    (saved,) = state.store.catalog().services.values()
    assert {view.key: saved.fields[view.key] for view in VIEWS} == {"days": False, "hours": False, "wind": True, "satellite": False}
    assert saved.fields["around"] == "1000" and saved.fields["wide"] is False
    # Off: the page says so, for the pages that are ticked only.
    read(browser.get("/ui/settings")).press(browser, "Save", headers=ORIGIN, satellite_on="0")
    page = read(browser.get(f"/ui/services/{saved.id}"))
    assert not state.satellite.on and [page.values[label] for label in ticks] == ["No", "No", "Yes", "No"] and "is off" not in str(page.status)
    page.press(browser, "Save", headers=ORIGIN, satellite="1")
    assert "EUMETSAT is off" in str(read(browser.get(f"/ui/services/{saved.id}")).status)
    read(browser.get("/ui/settings")).press(browser, "Save", headers=ORIGIN, satellite_on="1", weather_on="0")
    page = read(browser.get(f"/ui/services/{saved.id}"))
    assert "Open-Meteo is off" in str(page.status) and "EUMETSAT" not in str(page.status)
    page.press(browser, "Save", headers=ORIGIN, wind="0")
    assert "is off" not in str(read(browser.get(f"/ui/services/{saved.id}")).status)


def test_a_city_that_the_satellite_does_not_see(browser, state, meteo):
    page = read(browser.get("/ui/services/new?template=weather")).press(browser, "Save", headers=ORIGIN, name="Weather", city="Paris")
    texas = {"name": "Weather", "city": "Paris", "place": str(PARIS_TEXAS["id"])}
    answer = page.press(browser, "Save", headers=ORIGIN, **texas)
    assert answer.status_code == 400 and set(answer.problems) == {"satellite"} and not state.store.catalog().services
    assert "does not see this city" in answer.problems["satellite"] and answer.values["Place"].startswith("Paris, Texas")
    # Without this page, or for the other Paris.
    assert answer.press(browser, "Save", headers=ORIGIN, satellite="0").status_code == 303
    (saved,) = state.store.catalog().services.values()
    assert saved.fields["place"]["region"] == "Texas" and saved.fields["satellite"] is False
    page = read(browser.get(f"/ui/services/{saved.id}?places=1"))
    assert page.press(browser, "Save", headers=ORIGIN, place=str(PARIS["id"]), satellite="1").status_code == 303
    assert state.store.catalog().services[saved.id].fields["satellite"] is True


def test_a_city_that_cannot_be_looked_up(browser, state, meteo):
    page = read(browser.get("/ui/services/new?template=weather"))
    answer = page.press(browser, "Save", headers=ORIGIN, name="Weather", city="Nowhere")
    assert answer.status_code == 400 and "No place has this name" in answer.problems["city"]
    meteo.down = True
    answer = answer.press(browser, "Save", headers=ORIGIN, city="Lyon")
    assert "Open-Meteo does not answer" in answer.problems["city"]
    read(browser.get("/ui/settings")).press(browser, "Save", headers=ORIGIN, weather_on="0")
    answer = answer.press(browser, "Save", headers=ORIGIN)
    assert "Open-Meteo is off" in answer.problems["city"] and not state.store.catalog().services


def test_a_picture_service(browser, state):
    page = read(browser.get("/ui/services/new?template=picture"))
    answer = page.press(browser, "Save", headers=ORIGIN, name="Garden")
    assert answer.status_code == 400 and answer.problems["picture"].startswith("Picture File - is Required.")
    answer = upload(browser, answer, b"not a picture", name="notes.txt")
    assert "Choose a PNG or a JPEG file." in answer.problems["picture"]
    assert upload(browser, answer, image_file((400, 300), kind="JPEG"), name="C:\\pictures\\garden.jpg").status_code == 303
    id = last_id(browser, "services")
    page = read(browser.get(f"/ui/services/{id}"))
    assert page.values["Picture"] == "garden.jpg, 400 x 300"
    assert browser.get(f"/ui/services/{id}/picture").headers["content-type"] == "image/jpeg"
    # Another picture takes its place, and the first one leaves the database.
    assert upload(browser, page, image_file((10, 10)), name="small.png").status_code == 303
    assert [p.name for p in state.store.catalog().pictures.values()] == ["small.png"]


def test_a_menu_and_its_entries(browser, state):
    one, two = add_service(browser, "One"), add_service(browser, "Two")
    new = read(browser.get("/ui/menus/new"))
    assert new.values["Kind"] == "List with Icons" and new.focus == "name"
    id = add_menu(browser, "House", text_1="First", opens_1=f"service:{one}", icon_1="lamp", opens_2=f"service:{two}")
    menu = state.store.catalog().menus[id]
    assert [(e.text, e.opens, e.icon) for e in menu.entries] == [("First", f"service:{one}", "lamp"), ("", f"service:{two}", "")]
    page = read(browser.get(f"/ui/menus/{id}"))
    assert len([n for n in page.root.all("select") if n.attrs["name"].startswith("opens-")]) == 5  # two, and three empty rows
    # The second one goes up to the first place, before the one that has it.
    page.press(browser, "Save", headers=ORIGIN, order_2="1", text_3="New", opens_3=f"service:{one}", order_3="2")
    entries = state.store.catalog().menus[id].entries
    assert [e.text for e in entries] == ["", "New", "First"] and entries[0].opens == f"service:{two}"
    page = read(browser.get(f"/ui/menus/{id}"))
    page.press(browser, "Save", headers=ORIGIN, remove="3")
    assert len(state.store.catalog().menus[id].entries) == 2
    row = read(browser.get("/ui/menus")).rows[0]
    assert row == ["House", "", "List with Icons", "2", "0"]
    # A service that is deleted leaves the menu; the question says so.
    question = read(browser.get(f"/ui/services/{two}/delete"))
    assert question.values["Used by the Menus"] == "House" and "1 menu that opens it" in question.status[1][1]
    question.press(browser, "Delete", headers=ORIGIN)
    assert [e.opens for e in state.store.catalog().menus[id].entries] == [f"service:{one}"]


@pytest.mark.parametrize("typed, order", [
    ({}, "12345"), ({4: 1, 5: 2}, "45123"), ({5: 1, 4: 2}, "54123"), ({1: 4, 2: 5}, "34512"), ({1: 5}, "23451"), ({5: 1}, "51234"),
    ({1: 2}, "21345"), ({1: 2, 2: 1}, "21345"), ({2: None}, "13452"), ({1: 5, 2: 5}, "34512"), ({4: 1, 5: 1}, "45123"),
    ({1: 10, 2: 20, 3: 30, 4: 40, 5: 50}, "12345"), ({3: 0}, "31245"),
])
def test_each_entry_goes_to_the_number_that_was_typed(typed, order):
    rows = [(n, typed.get(n, n), Entry(str(n), "service:1")) for n in range(1, 6)]
    assert "".join(entry.text for entry in in_order(rows)) == order
    # A new one: at the end, or at the number that was typed for it.
    if not typed:
        assert "".join(e.text for e in in_order([*rows, (None, 6, Entry("6", "service:1"))])) == "123456"
        assert "".join(e.text for e in in_order([*rows, (None, 2, Entry("6", "service:1"))])) == "162345"


def test_a_form_that_is_not_whole_changes_nothing(browser, state):
    """A page whose end had not arrived when Save was clicked."""
    one = add_service(browser, "One")
    id = add_menu(browser, "House", **{f"opens_{n}": f"service:{one}" for n in (1, 2, 3)})
    state.store.allow(f"menu:{id}", [LARGE])
    before = state.store.catalog()
    for path, last in ((f"/ui/menus/{id}", "whole"), (f"/ui/menus/{id}", "order-3"), (f"/ui/menus/{id}", "text-2"),
                       (f"/ui/services/{one}", "whole"), (f"/ui/phones/{LARGE}", "whole")):
        _method, address, fields = read(browser.get(path)).form()
        kept = {key: value for key, value in fields if key != last}
        assert len(kept) < len(dict(fields))
        answer = browser.post(urlsplit(address).path, data=kept, headers=ORIGIN)
        assert answer.status_code == 400 and "The form is not complete." in answer.text, (path, last)
    assert state.store.catalog() == before


def test_what_a_page_that_comes_back_says_of_the_file_and_of_the_phones(browser, state):
    one = add_service(browser, "One")
    id = add_menu(browser, "Plan", kind="picture", opens_1=f"service:{one}")
    state.store.allow(f"menu:{id}", [COLOR_TOUCH, LARGE])
    page = read(browser.get(f"/ui/menus/{id}"))
    assert "The file was not kept" not in page.html
    answer = upload(browser, page, image_file((300, 200)), zone_1="10, 10, 40, 100", order_1="x", remove_phone=LARGE)
    assert answer.status_code == 400 and set(answer.problems) == {"order-1"} and "The file was not kept: choose it again." in answer.html
    assert upload(browser, answer, image_file((300, 200)), order_1="1").status_code == 303
    assert state.store.catalog().phones_of(f"menu:{id}") == [COLOR_TOUCH] and state.store.catalog().menus[id].picture
    # A service: a name that is taken, then a city that several places have.
    weather = state.store.save_service(weather_service("Weather"), "bjones")
    state.store.allow(f"service:{weather}", [COLOR_TOUCH, LARGE])
    page = read(browser.get(f"/ui/services/{weather}"))
    answer = page.press(browser, "Save", headers=ORIGIN, name="One", remove_phone=LARGE)
    answer = answer.press(browser, "Save", headers=ORIGIN, name="Weather", city="Paris")
    assert answer.status[0][1].startswith("Several places")
    assert answer.press(browser, "Save", headers=ORIGIN).status_code == 303
    assert state.store.catalog().phones_of(f"service:{weather}") == [COLOR_TOUCH]


def test_another_place_with_the_same_name(browser, state, meteo):
    page = read(browser.get("/ui/services/new?template=weather")).press(browser, "Save", headers=ORIGIN, name="Weather", city="Paris")
    page.press(browser, "Save", headers=ORIGIN)
    id = last_id(browser, "services")
    assert f"/services/{id}?places=1" in browser.get(f"/ui/services/{id}").text
    page = read(browser.get(f"/ui/services/{id}?places=1"))
    assert page.status == [("info", "Choose a place, then click Save.")] and page.values["Place"] == "Paris, Île-de-France, France"
    page.press(browser, "Save", headers=ORIGIN, place="4717560", satellite="0")
    assert state.store.catalog().services[id].fields["place"]["region"] == "Texas"
    assert read(browser.get(f"/ui/services/{id}?places=1")).values["Place"] == "Paris, Texas, United States"
    read(browser.get(f"/ui/services/{id}")).press(browser, "Save", headers=ORIGIN, city="Lyon")
    page = read(browser.get(f"/ui/services/{id}?places=1"))
    assert ("info", "No other place has this name.") in page.status and page.values["Place"].startswith("Lyon, ")
    state.weather._places.clear()
    meteo.down = True
    page = read(browser.get(f"/ui/services/{id}?places=1"))
    assert "could not be looked up" in str(page.status) and page.values["Place"].startswith("Lyon, ")


def test_a_place_that_open_meteo_no_longer_gives(browser, state, meteo):
    kentucky = place({**PARIS_TEXAS, "id": 6955, "admin1": "Kentucky"})
    id = state.store.save_service(weather_service("Weather", "days", city=kentucky), "bjones")

    def region():
        return state.store.catalog().services[id].fields["place"]["region"]

    # It is first in the list, and stays when nothing else is chosen.
    page = read(browser.get(f"/ui/services/{id}?places=1"))
    assert page.values["Place"] == "Paris, Kentucky, United States"
    assert page.press(browser, "Save", headers=ORIGIN, about="Of the office").status_code == 303 and region() == "Kentucky"
    # The only other one is shown too.
    state.weather._places.clear()
    meteo.places["paris"] = meteo.places["paris"][:1]
    page = read(browser.get(f"/ui/services/{id}?places=1"))
    assert ("info", "Choose a place, then click Save.") in page.status
    assert page.press(browser, "Save", headers=ORIGIN, place="2988507").status_code == 303 and region() == "Île-de-France"


def test_the_place_of_another_city_does_not_stay(browser, state, meteo):
    add_service(browser, "Taken")
    id = state.store.save_service(weather_service("Weather", "days", city=PARIS_TEXAS), "bjones")
    page = read(browser.get(f"/ui/services/{id}?places=1")).press(browser, "Save", headers=ORIGIN, name="Taken", city="Lyon")
    assert page.status_code == 409 and page.values["Place"].startswith("Lyon, ")


def test_a_copy_whose_original_changes_meanwhile(browser, state):
    one, two = add_service(browser, "One"), add_service(browser, "Two")
    id = add_menu(browser, "House", opens_1=f"service:{one}", icon_1="lamp", opens_2=f"service:{two}")
    copy = read(browser.get(f"/ui/menus/new?copy={id}"))
    read(browser.get(f"/ui/menus/{id}")).press(browser, "Save", headers=ORIGIN, order_2="1")
    answer = copy.press(browser, "Save", headers=ORIGIN, name="House 2")
    assert answer.status_code == 409 and "“House” was changed by bjones" in answer.status[0][1]
    assert answer.values["Name"] == "" and len(state.store.catalog().menus) == 1
    state.store.delete([f"menu:{id}"], "bjones")
    answer = answer.press(browser, "Save", headers=ORIGIN, name="House 2")
    assert answer.status_code == 409 and "The menu that this page copied was deleted" in answer.status[0][1]
    assert not state.store.catalog().menus and answer.press(browser, "Save", headers=ORIGIN, name="House 2").status_code == 303
    copy = read(browser.get(f"/ui/services/new?copy={one}"))
    read(browser.get(f"/ui/services/{one}")).press(browser, "Save", headers=ORIGIN, text="Changed")
    answer = copy.press(browser, "Save", headers=ORIGIN, name="One 2")
    assert answer.status_code == 409 and answer.values["Text"] == "Changed"
    state.store.delete([f"service:{one}"], "bjones")
    answer = answer.press(browser, "Save", headers=ORIGIN, name="One 2")
    assert answer.status_code == 409 and "The service that this page copied was deleted" in answer.status[0][1]


def test_a_deletion_changes_the_menus_that_lose_an_entry(browser, state):
    one = add_service(browser, "One")
    id = state.store.save_menu(Menu(name="House", entries=(Entry("", f"service:{one}"),)), "asmith")
    other = state.store.save_menu(Menu(name="Other"), "asmith")
    page = read(browser.get(f"/ui/menus/{id}"))
    read(browser.get(f"/ui/services/{one}/delete")).press(browser, "Delete", headers=ORIGIN)
    answer = page.press(browser, "Save", headers=ORIGIN, about="x")
    assert answer.status_code == 409 and "was changed by bjones" in answer.status[0][1]
    assert state.store.catalog().menus[other].set_by == "asmith"


def test_a_menu_deleted_while_the_page_of_a_phone_is_open(browser, state):
    first, second = add_menu(browser, "One"), add_menu(browser, "Two")
    page = read(browser.get(f"/ui/phones/{LARGE}"))
    state.store.delete([f"menu:{first}"], "bjones")
    page.press(browser, "Save", headers=ORIGIN, menus=[str(first), str(second)])
    status = read(browser.get(f"/ui/phones/{LARGE}")).status
    assert ("info", "Update successful") in status and f'"{first}" was not found' in str(status)
    assert state.store.catalog().allowed == {LARGE: {f"menu:{second}"}}


def test_a_number_that_psm_never_gave(browser):
    for number in ("99", "9" * 18, "9" * 26, "9" * 5000):
        for path in (f"/ui/menus/{number}", f"/ui/services/{number}", f"/ui/menus/{number}/delete", f"/ui/menus/{number}/picture"):
            assert browser.get(path).status_code == 404, len(number)
    page = read(browser.get("/ui/menus")) if add_menu(browser, "House") else None
    assert page.press(browser, "Delete Selected", headers=ORIGIN, tick=["9" * 5000]).status_code == 303


def test_a_row_that_opens_nothing_is_refused(browser, state):
    one = add_service(browser, "One")
    answer = read(browser.get("/ui/menus/new")).press(browser, "Save", headers=ORIGIN, name="House", text_1="Nothing",
                                                      opens_2=f"service:{one}", order_2="x")
    assert answer.status_code == 400 and set(answer.problems) == {"opens-1", "order-2"} and answer.focus == "opens-1"
    assert "Entry 1: Opens" in answer.status[0][1] and not state.store.catalog().menus
    assert answer.press(browser, "Save", headers=ORIGIN, text_1="", order_2="1").status_code == 303


def test_a_menu_on_a_picture(browser, state):
    one = add_service(browser, "One")
    id = add_menu(browser, "Plan", kind="picture", opens_1=f"service:{one}")
    page = read(browser.get(f"/ui/menus/{id}"))
    assert ("warning", "This menu has no picture yet: the phones show its list.") in page.status
    answer = upload(browser, page, image_file((300, 200)), zone_1="10, 10, 400, 100")
    assert answer.status_code == 400 and "inside the picture (300 x 200)" in answer.problems["zone-1"]
    assert upload(browser, answer, image_file((300, 200)), zone_1="10 10 150 100").status_code == 303
    page = read(browser.get(f"/ui/menus/{id}"))
    assert page.values["Picture"] == "plan.png, 300 x 200" and page.status == [("info", "Update successful")]
    assert state.store.catalog().menus[id].entries[0].zone == (10, 10, 150, 100)
    assert browser.get(f"/ui/menus/{id}/picture").headers["content-type"] == "image/png"
    # A copy has the same picture and the same zones. It stays when the first menu is deleted.
    copy = page.press(browser, "Copy")
    assert copy.values["Name"] == "" and "This is a copy of “Plan”" in copy.status[0][1]
    assert copy.press(browser, "Save", headers=ORIGIN, name="Plan 2").status_code == 303
    page.press(browser, "Delete").press(browser, "Delete", headers=ORIGIN)
    kept = state.store.catalog()
    assert [(m.name, m.entries[0].zone, m.picture in kept.pictures) for m in kept.menus.values()] == [("Plan 2", (10, 10, 150, 100), True)]


def test_a_menu_that_somebody_else_changed(browser, state):
    id = add_menu(browser, "House")
    page = read(browser.get(f"/ui/menus/{id}"))
    read(browser.get(f"/ui/menus/{id}")).press(browser, "Save", headers=ORIGIN, about="First")
    answer = page.press(browser, "Save", headers=ORIGIN, about="Second")
    assert answer.status_code == 409 and "was changed by bjones" in answer.status[0][1]
    assert state.store.catalog().menus[id].about == "First"


def test_the_phones_of_a_menu(browser, state):
    id = add_menu(browser, "House")
    page = read(browser.get(f"/ui/menus/{id}")).press(browser, "Add Phones")
    assert page.title == "Add Phones to “House”" and len(page.rows) == len(PHONES)
    assert page.press(browser, "Add Selected", headers=ORIGIN).status_code == 303
    assert "no Phones currently selected" in read(browser.get(f"/ui/menus/{id}/phones")).status[0][1]
    page.press(browser, "Add Selected", headers=ORIGIN)  # the form of a page serves once
    page = read(browser.get(f"/ui/menus/{id}/phones"))
    page.press(browser, "Add Selected", headers=ORIGIN, tick=[COLOR_TOUCH, LARGE, "SEP000000000000"])
    assert state.store.catalog().phones_of(f"menu:{id}") == [COLOR_TOUCH, LARGE]
    page = read(browser.get(f"/ui/menus/{id}"))
    assert COLOR_TOUCH in page.groups["Phones"].text and "Living Room" in page.groups["Phones"].text
    assert len(read(browser.get(f"/ui/menus/{id}/phones")).rows) == len(PHONES) - 2
    page.press(browser, "Save", headers=ORIGIN, remove_phone=LARGE)
    assert state.store.catalog().phones_of(f"menu:{id}") == [COLOR_TOUCH]


def test_a_phone_and_what_it_may_open(browser, state):
    service, menu = add_service(browser, "Message"), add_menu(browser, "House")
    page = read(browser.get("/ui/phones"))
    assert [row[2] for row in page.rows] == [phone[2] for phone in PHONES]
    page = read(browser.get(f"/ui/phones/{CORDLESS}"))
    assert page.values["Registration"].startswith("Registered with") and page.values["IP Address"] == "192.0.2.23"
    assert page.values["What This Model Shows"].startswith("Everything 176 x 140")
    page.press(browser, "Save", headers=ORIGIN, menus=str(menu), services=str(service))
    assert state.store.catalog().allowed == {CORDLESS: {f"menu:{menu}", f"service:{service}"}}
    page = read(browser.get(f"/ui/phones/{CORDLESS}"))
    assert page.values["Menus"] == "House" and page.values["Services"] == "Message" and f"phone/menu/{menu}?name=" in page.html
    assert read(browser.get("/ui/phones?field=opens&op=exact&q=house")).rows[0][0] == CORDLESS
    page.press(browser, "Save", headers=ORIGIN, menus=None, services=None)
    assert state.store.catalog().allowed == {}
    assert browser.get("/ui/phones/SEP0").status_code == 404


def test_delete_selected(browser, state):
    ids = [add_service(browser, name) for name in ("One", "Two", "Three")]
    page = read(browser.get("/ui/services"))
    question = page.press(browser, "Delete Selected", headers=ORIGIN, tick=[str(ids[0]), str(ids[2]), "99"])
    assert "one or more Services" in question.status[1][1] and '"99" was not found' in question.status[0][1]
    question.press(browser, "Delete", headers=ORIGIN)
    assert [s.name for s in state.store.catalog().services.values()] == ["Two"]
    assert ("info", "2 records deleted") in read(browser.get("/ui/services")).status


def test_the_settings(browser, state):
    page = read(browser.get("/ui/settings"))
    assert page.values["Open-Meteo"] == "Enabled" and "Delete the API Key" not in page.values
    page.press(browser, "Save", headers=ORIGIN, weather_units="f", weather_key="abc-123")
    assert state.weather.options.fahrenheit and state.weather.options.key == "abc-123"
    answer = browser.get("/ui/settings")
    assert "abc-123" not in answer.text and read(answer).values["Units"] == "Fahrenheit"
    read(answer).press(browser, "Save", headers=ORIGIN, phones_language="fr")
    assert state.options["phones.language"] == "fr" and state.weather.options.key == "abc-123"  # an empty field keeps it
    read(browser.get("/ui/settings")).press(browser, "Save", headers=ORIGIN, weather_forget="1", weather_units="c")
    assert state.store.settings() == {"phones.language": "fr"}  # only what is not the default


@pytest.mark.parametrize("change, headers", [
    ({"csrf": "another"}, ORIGIN), ({}, {"Origin": "https://evil.example.net"}), ({}, {}),
])
def test_a_form_that_is_not_ours_is_refused(browser, state, change, headers):
    _method, _address, fields = read(browser.get("/ui/menus/new")).form()
    assert browser.post("/ui/menus/new", data={**dict(fields), "name": "House", **change}, headers=headers).status_code == 403
    assert not state.store.catalog().menus


def test_what_is_typed_is_only_text_on_the_pages(browser):
    id = add_service(browser, "<b>x</b>", about='"><script>alert(1)</script>')
    add_menu(browser, "House", opens_1=f"service:{id}")
    for path in (f"/ui/services/{id}", "/ui/services", "/ui/menus", f"/ui/phones/{LARGE}", f"/ui/services/{id}/delete"):
        text = browser.get(path).text
        assert "<b>x" not in text and "<script>alert" not in text, path


def test_the_online_help(browser):
    for topic in ("", "overview", "settings", "menus", "services", "phones", "models", "troubleshooting"):
        assert browser.get(f"/ui/help/{topic}").status_code == 200, topic
    assert "This is a required field." in browser.get("/ui/help/services").text  # from the description of the fields


def test_health_answers_with_and_without_voice_apps(browser, fake):
    said = browser.get("/health").json()
    assert said["ready"] is True and said["CUCM's phones"]["phones"] == len(PHONES) and said["weather"] == "no problem"
    fake.down = True
    assert browser.get("/ui/about").status_code == 503
    assert browser.get("/health").status_code == 503
