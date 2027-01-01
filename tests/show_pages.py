"""The pages in the browser of your own computer, to write them without a server:

    python tests/show_pages.py        then open http://127.0.0.1:8089/psm/

For development only. Somebody is always logged in, CUCM's images are missing, the phones, the weather, the satellite and Home Assistant are
made up, and what is saved is lost at the end. What a phone receives: http://127.0.0.1:8089/psm/phone/menu/1?name=SEP00005E005301 (each request
seems to come from the phone that it names). After Logout, and after a change of the Python code, start it again."""

import io
import re
import tempfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import uvicorn
from conftest import (
    ADDRESS,
    CORDLESS,
    LARGE,
    LIVING,
    PARIS,
    PHONES,
    TEXT_ONLY,
    FakeCucm,
    FakeEumetsat,
    FakeHomeAssistant,
    FakeOpenMeteo,
    weather_service,
)
from conftest import COLOR_TOUCH as TOUCH
from PIL import Image, ImageDraw
from voiceapps_client import COOKIE, testing
from voiceapps_client.testing import FakeVoiceApps

from voicepsm import pictures
from voicepsm.automatic import key_of
from voicepsm.config import Config
from voicepsm.cucm.services import Cucm
from voicepsm.homeassistant import HomeAssistant
from voicepsm.rooms import ONE_ROOM, TEMPLATE, Room, with_rooms
from voicepsm.satellite import Satellite
from voicepsm.server import State, create_app
from voicepsm.store import Entry, Menu, Service, Store
from voicepsm.weather import Weather
from voicepsm.web.views import Views

PORT = 8089


def plan() -> bytes:
    """A plan of a house: the picture of a menu."""
    image = Image.new("RGB", (596, 336), (246, 243, 236))
    draw = ImageDraw.Draw(image)
    for box, color in (((20, 20, 300, 200), (222, 234, 246)), ((300, 20, 576, 160), (250, 232, 205)),
                       ((300, 160, 576, 316), (223, 240, 221)), ((20, 200, 300, 316), (240, 224, 236))):
        draw.rectangle(box, fill=color, outline=(70, 76, 84), width=5)
    for door in ((285, 90, 315, 130), (420, 155, 460, 165), (130, 195, 170, 205)):
        draw.rectangle(door, fill=(246, 243, 236))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


# The rooms of the house: (the area, its name, its things: the entity, its name without the one of the room, its state, more of it).
HOUSE = (
    ("living", "Living Room", (
        ("light.living_ceiling", "Ceiling", "on", {}), ("light.living_floor", "Floor Lamp", "off", {}),
        ("light.living", "", "on", {"entity_id": ["light.living_ceiling", "light.living_floor"]}),
        ("scene.living_movie", "Movie", "unknown", {"entity_id": ["light.living_ceiling"]}))),
    ("kitchen", "Kitchen", (
        ("light.kitchen_worktop", "Worktop", "on", {}), ("light.kitchen_table", "Table", "off", {}),
        ("scene.kitchen_cooking", "Cooking", "unknown", {"entity_id": ["light.kitchen_worktop"]}),
        ("scene.kitchen_dinner", "Dinner", "unknown", {"entity_id": ["light.kitchen_table"]}),
        ("sensor.kitchen_temperature", "Temperature", "20.9", {"device_class": "temperature", "unit_of_measurement": "°C"}))),
    ("bedroom", "Bedroom", (
        ("light.bedroom_ceiling", "Ceiling Light", "on", {}), ("light.bedroom_bedside", "Bedside Lamp", "off", {}),
        ("scene.bedroom_bright", "Bright", "unknown", {"entity_id": ["light.bedroom_ceiling", "light.bedroom_bedside"]}),
        ("scene.bedroom_reading", "Reading", "unknown", {"entity_id": ["light.bedroom_bedside"]}),
        ("scene.bedroom_night", "Night", "unknown", {"entity_id": ["light.bedroom_ceiling", "light.bedroom_bedside"]}),
        ("sensor.bedroom_temperature", "Temperature", "19.4", {"device_class": "temperature", "unit_of_measurement": "°C"}),
        ("switch.bedroom_tv", "TV Outlet", "on", {"device_class": "outlet"}),
        ("scene.good_night", "Good Night", "unknown", {"entity_id": ["light.bedroom_bedside", "light.living_floor", "light.kitchen_table"]}),
        ("scene.wake_up", "Wake Up", "unknown", {"entity_id": ["light.bedroom_ceiling", "cover.bedroom"]}))),
    ("bathroom", "Bathroom", (
        ("light.bathroom_mirror", "Mirror", "off", {}), ("fan.bathroom", "Fan", "off", {}),
        ("sensor.bathroom_humidity", "Humidity", "61", {"device_class": "humidity", "unit_of_measurement": "%"}))),
    ("garden", "Garden", (
        ("light.garden_path", "Path", "off", {}), ("light.garden_terrace", "Terrace", "off", {}),
        ("scene.garden_evening", "Evening", "unknown", {"entity_id": ["light.garden_path", "light.garden_terrace"]}))),
    ("", "", (("scene.holidays", "Holidays", "unknown", {"entity_id": ["light.living_floor", "light.garden_path"]}),
              ("light.spare", "Spare Lamp", "off", {}))))


def home_assistant() -> FakeHomeAssistant:
    """Home Assistant, with the rooms of HOUSE. What the other tests have in it stays, in no registry."""
    home = FakeHomeAssistant()
    for area, room, things in HOUSE:
        if area:
            home.area(area, room)
        for id, name, state, more in things:
            home.add(id, f"{room} {name}".strip(), area, state, **more)
    return home


def fill(store: Store, server: str) -> None:
    """Five services, two menus, and the phones that open them. `server`: the id of Home Assistant in Voice Apps."""
    by = "bjones"
    lyon = store.save_service(replace(weather_service("Weather in Lyon"), about="For the living room"), by)
    paris = store.save_service(weather_service("Weather in Paris", "days", "wind", city=PARIS), by)
    wifi = store.save_service(Service(name="Wi-Fi for Guests", template="text", fields={
        "text": "Network: Guests\nAsk Alice for the password."}), by)
    house = store.save_menu(Menu(name="Plan of the House", kind="picture", wide=True, entries=(
        Entry("Living Room", f"service:{lyon}", zone=(20, 20, 300, 200)), Entry("Office", f"service:{paris}", zone=(300, 20, 576, 160)),
        Entry("Guest Room", f"service:{wifi}", zone=(300, 160, 576, 316)))), by, pictures.take("plan.png", plan()))
    menu = store.save_menu(Menu(name="House", title="Maison", about="The first menu of the family", kind="icons", entries=(
        Entry("", f"service:{lyon}", "weather"), Entry("Rooms", f"menu:{house}", "picture"),
        Entry("Wi-Fi", f"service:{wifi}", "text"))), by)
    store.allow(f"menu:{menu}", [TOUCH, CORDLESS, LARGE, TEXT_ONLY])
    store.allow(f"service:{paris}", [LARGE])
    # Home Assistant fills its rooms, but the living room, which is filled by hand.
    living = replace(LIVING, name="Living Room", server=server, scenes=LIVING.scenes[:1] + LIVING.scenes[2:])
    rooms = store.save_service(with_rooms(Service(name="House", about="The scenes and the devices of the house", template=TEMPLATE), [
        living, Room(key_of(server, "living"), "", "", server, area="living", hidden=True)], automatic=[server]), by)
    store.allow(f"service:{rooms}", [LARGE, TEXT_ONLY, CORDLESS])
    store.save_service(Service(name="Bedroom", about="For the phone of the bedroom", template=ONE_ROOM, fields={
        "house": rooms, "room": key_of(server, "bedroom"), "called": "Bedroom"}), by)


def pages(folder: Path, site: str = f"http://127.0.0.1:{PORT}"):
    """The application, with what Apache and the login page add to each request: the header of HTTPS, the cookie, the address.
    As Apache does, /psm/phone/ is /phone/, and the rest of /psm/ is /ui/."""
    if not any(app["key"] == "voice-psm" for app in testing.APPS):  # the menu Navigation shows the application that is open
        testing.APPS = ({"key": "voice-psm", "name": "Phone Services Manager", "url": "/psm/about"}, *testing.APPS)
    fake = FakeVoiceApps("voice-psm", phones=True, password=True, systems=True)
    for name, ip, model, protocol, locale, about in PHONES:
        fake.add_phone(name, ip, model=model, protocol=protocol, locale=locale, description=about, owner="bjones")
    cookie = fake.log_in(previous_login=(datetime.now(UTC).isoformat(), "192.0.2.10"))
    config = Config(folder / "config.toml", folder / "show.db", "", f"{site}/psm")
    store = Store(config.database)
    fill(store, fake.add_system("Home", "http://ha.example.net:8123"))
    eumetsat, cucm = FakeEumetsat(), FakeCucm()
    # The service of Lyon is in CUCM, with two phones subscribed to it; the one of Paris is not.
    lyon = cucm.add("Weather in Lyon", f"{config.phone_base_url}/service/1?name=#DEVICENAME#")
    cucm.subscribe(TOUCH, lyon)
    cucm.subscribe(CORDLESS, lyon)
    bedroom = cucm.add("Bedroom", f"{config.phone_base_url}/service/5?name=#DEVICENAME#")
    cucm.subscribe(TOUCH, bedroom)
    cucm.subscribe(CORDLESS, bedroom)
    assistant = home_assistant()
    state = State(config, store, fake.client(), Weather(httpx.MockTransport(FakeOpenMeteo())),
                  Satellite(httpx.MockTransport(eumetsat), now=lambda: eumetsat.now),
                  Cucm(config.phone_base_url, httpx.MockTransport(cucm)), HomeAssistant(httpx.MockTransport(assistant), assistant.connection))
    app = create_app(state, Views(state))
    added = [(b"x-voice-psm-https", b"1"), (b"cookie", f"{COOKIE}={cookie}".encode())]

    async def as_apache(scope, receive, send):
        if scope["type"] == "http":
            phone = parse_qs(scope["query_string"].decode()).get("name", [""])[0]
            headers = [h for h in scope["headers"] if h[0] != b"cookie"] + added
            path = re.sub(r"^/psm/(phone/)?", lambda found: "/phone/" if found[1] else "/ui/", scope["path"])
            scope = {**scope, "path": path, "headers": [*headers, (b"x-forwarded-for", ADDRESS.get(phone, "").encode())]}
        await app(scope, receive, send)

    return as_apache


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        uvicorn.run(pages(Path(name)), host="127.0.0.1", port=PORT)
