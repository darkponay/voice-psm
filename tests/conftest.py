"""What the tests share: PSM as Apache, Voice Apps, CUCM, its phones and Open-Meteo see it, without any of them."""

import io
import json
import re
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

import httpx
import pytest
from defusedxml import ElementTree
from PIL import Image
from starlette.testclient import TestClient
from voiceapps_client import COOKIE
from voiceapps_client.reading import read
from voiceapps_client.testing import PUBLISHER, FakeVoiceApps

from voicepsm.config import Config
from voicepsm.cucm.services import Cucm
from voicepsm.homeassistant import HomeAssistant
from voicepsm.rooms import TEMPLATE, Line, Room, with_rooms
from voicepsm.satellite import Satellite
from voicepsm.server import State, create_app
from voicepsm.store import Service, Store
from voicepsm.templates import VIEWS
from voicepsm.weather import Place, Weather
from voicepsm.web.rooms import short
from voicepsm.web.views import Views

SITE = "https://testserver"
ORIGIN = {"Origin": SITE}  # browsers send it with every form

# The phones of the tests: (name, address, model, protocol, locale, description). MAC and IP addresses reserved for examples.
PHONES = (
    ("SEP00005E005301", "192.0.2.21", "Cisco 7975", "SCCP", "fr_FR", "Living Room"),
    ("SEP00005E005303", "192.0.2.23", "Cisco 7925", "SCCP", "en_US", "Cordless"),
    ("SEP00005E005304", "192.0.2.24", "Cisco 8845", "SIP", "de_DE", "Office"),
    ("SEP00005E005305", "192.0.2.25", "Cisco 7841", "SIP", "es_ES", "Garage"),
    ("SEP00005E005306", "192.0.2.26", "Cisco 7942", "SCCP", "it_IT", "Workshop"),
)
COLOR_TOUCH, CORDLESS, LARGE, TEXT_ONLY, GRAY = (phone[0] for phone in PHONES)
ADDRESS = {phone[0]: phone[1] for phone in PHONES}

LYON = {"id": 2996944, "name": "Lyon", "admin1": "Auvergne-Rhône-Alpes", "country": "France", "latitude": 45.74846, "longitude": 4.84671}
PARIS = {"id": 2988507, "name": "Paris", "admin1": "Île-de-France", "country": "France", "latitude": 48.85341, "longitude": 2.3488}
PARIS_TEXAS = {"id": 4717560, "name": "Paris", "admin1": "Texas", "country": "United States", "latitude": 33.66094,
               "longitude": -95.55551}


def place(found):
    """A place, as Open-Meteo gives it, in PSM."""
    return Place(found["id"], found["name"], found["admin1"], found["country"], found["latitude"], found["longitude"])


def weather_service(name, *pages, city=LYON, **fields):
    """A weather service with these pages (days, hours, wind, satellite), or with all of them."""
    city = city if isinstance(city, Place) else place(city)
    return Service(name=name, template="weather", fields={
        "city": city.name, **{view.key: not pages or view.key in pages for view in VIEWS}, "wide": False, "around": "500",
        "place": city.dump(), **fields})


class FakeOpenMeteo:
    """Answers in the place of Open-Meteo."""

    def __init__(self):
        self.places = {"lyon": [LYON], "paris": [PARIS, PARIS_TEXAS]}
        self.down = False
        self.asked = []  # (host, path, parameters)
        self.temperature = 7.4
        self.today = date(2026, 12, 30)  # a Wednesday

    def __call__(self, request):
        params = dict(request.url.params)
        self.asked.append((request.url.host, request.url.path, params))
        if self.down:
            raise httpx.ConnectError("no route", request=request)
        if request.url.path == "/v1/search":
            found = self.places.get(params["name"].casefold())
            return httpx.Response(200, json={"generationtime_ms": 0.5, **({"results": found} if found else {})})
        days = [(self.today + timedelta(i)).isoformat() for i in range(int(params["forecast_days"]))]
        hours = [datetime(self.today.year, self.today.month, self.today.day, 14) + timedelta(hours=i)
                 for i in range(int(params["forecast_hours"]))]
        return httpx.Response(200, json={
            "utc_offset_seconds": 3600, "timezone": "Europe/Paris",
            "hourly": {"time": [at.isoformat(timespec="minutes") for at in hours], "is_day": [int(8 <= at.hour < 17) for at in hours],
                       "temperature_2m": [round(6 - abs(at.hour - 14) * 0.7 + i * 0.05, 1) for i, at in enumerate(hours)],
                       "precipitation": [max(0, round(2.4 - abs(i - 9) * 0.5, 1)) for i in range(len(hours))],
                       "wind_speed_10m": [12 + i % 24 for i in range(len(hours))],
                       "wind_gusts_10m": [None if i == 5 else 30 + 2 * (i % 24) for i in range(len(hours))]},
            "current": {"time": f"{days[0]}T14:15", "temperature_2m": self.temperature, "weather_code": 2, "is_day": 1},
            "daily": {"time": days, "weather_code": [2, 61, 73, 95], "temperature_2m_max": [9.4, 11.2, -2.6, 28.0],
                      "temperature_2m_min": [-4.2, 2.0, -12.0, 14.0]}})


class FakeCucm:
    """Answers in the place of CUCM, to AXL: its IP Phone Services, who is subscribed to them, who is logged in where."""

    def __init__(self):
        self.services = {}  # uuid -> the columns of telecasterservice
        self.subscriptions = []  # (uuid of the subscription, of the service, the device, its own copy of the address)
        self.devices = {name: (about, model, "1") for name, _ip, model, _protocol, _locale, about in PHONES}
        self.logins = {}  # a phone -> a device profile
        self.status = 200  # of every answer
        self.fault = ""  # what it says when it refuses
        self.silent = set()  # the operations that are done without an answer
        self.asked = []  # the operations
        self.sent = []  # (operation, what was written)
        self.restarted = []  # the phones that CUCM restarted
        self.wrong = []  # the requests that no CUCM would take: PSM hides what is raised here

    def add(self, name, url, *, enabled=True, everywhere=False, secure=""):
        """Somebody adds a service in CUCM Administration. `url`: the number of a service of PSM, or an address."""
        id = str(uuid.uuid4())
        self.services[id] = {"name": name, "url": service_url(url) if isinstance(url, int) else url, "secureurl": secure,
                             "enabled": "ft"[enabled], "enterprise": "ft"[everywhere], "ascii": name}
        return id

    def add_profile(self, name, about, model="Cisco 7975"):
        self.devices[name] = (about, model, "254")

    def subscribe(self, device, service, url=""):
        """A subscription has its own copy of the address."""
        self.subscriptions.append((str(uuid.uuid4()), service, device, url or self.services[service]["url"]))

    def unsubscribe(self, device):
        self.subscriptions = [row for row in self.subscriptions if row[2] != device]

    def __call__(self, request):
        try:
            return self._answer(request)
        except httpx.HTTPError:
            raise
        except Exception as problem:
            self.wrong.append(repr(problem))
            raise

    def _answer(self, request):
        assert str(request.url) == f"https://{PUBLISHER}:8443/axl/" and request.headers["authorization"].startswith("Basic ")
        root = ElementTree.fromstring(request.content)
        body = next(e for e in root.iter() if e.tag.endswith("}Body"))[0]
        operation = body.tag.rpartition("}")[2]
        assert request.headers["soapaction"] == f'"CUCM:DB ver=15.0 {operation}"'
        self.asked.append(operation)
        if self.status != 200:
            return httpx.Response(self.status, text="<html>no</html>")
        if self.fault and operation != "executeSQLQuery":
            return httpx.Response(500, text=self._envelope(
                f"<soapenv:Fault><faultcode>soapenv:Client</faultcode><faultstring>{escape(self.fault)}</faultstring></soapenv:Fault>"))
        answer = self._rows(body[0].text) if operation == "executeSQLQuery" else self._write(operation, body)
        if operation in self.silent:
            raise httpx.ReadTimeout("too long", request=request)
        return httpx.Response(200, text=self._envelope(f"<ns:{operation}Response><return>{answer}</return></ns:{operation}Response>"))

    @staticmethod
    def _envelope(inside):
        return ('<?xml version="1.0"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"><soapenv:Body>'
                f'<x xmlns:ns="http://www.cisco.com/AXL/API/15.0">{inside}</x></soapenv:Body></soapenv:Envelope>')

    def _rows(self, query):
        skip, first = map(int, re.search(r"SELECT SKIP ([0-9]+) FIRST ([0-9]+) ", query).groups())
        if "FROM telecasterservice" in query:
            rows = [{"pkid": id, **service} for id, service in self.services.items()]
        elif "FROM extensionmobilitydynamic" in query:
            rows = [{"pkid": f"{i:036}", "devicename": phone, "profilename": profile} for i, (phone, profile) in enumerate(self.logins.items())]
        else:
            wanted = set(re.findall(r"'([0-9a-f-]{36})'", query))
            assert wanted or "tss.serviceurl LIKE '%/phone/service/%'" in query, query
            rows = [{"pkid": id, "service": service, "enabled": self.services[service]["enabled"], "devicename": device, "tkclass": kind,
                     "devdesc": about, "modelname": model, "suburl": url}
                    for id, service, device, url in self.subscriptions for about, model, kind in [self.devices[device]]
                    if (service in wanted if wanted else "/phone/service/" in url)]
        rows = sorted(rows, key=lambda row: row["pkid"])[skip:skip + first]
        return "".join("<row>" + "".join(f"<{key}>{escape(value)}</{key}>" for key, value in row.items()) + "</row>" for row in rows)

    def _write(self, operation, body):
        values = {e.tag.rpartition("}")[2]: e.text or "" for e in body.iter() if len(e) == 0}
        self.sent.append((operation, values))
        if operation == "addIpPhoneServices":
            id = self.add(values["serviceName"], values["serviceUrl"], enabled=values["enabled"] == "true",
                          everywhere=values["enterpriseSubscription"] == "true")
            self.services[id]["ascii"] = values["asciiServiceName"]
            return f"{{{id.upper()}}}"
        id = values["uuid"].strip("{}").lower()
        if operation == "updateIpPhoneServices":
            columns = {"newServiceName": "name", "asciiServiceName": "ascii", "serviceUrl": "url", "secureServiceUrl": "secureurl"}
            self.services[id] |= {columns[key]: value for key, value in values.items() if key != "uuid"}
        else:
            assert operation == "removeIpPhoneServices"
            del self.services[id]
            self.restarted += [row[2] for row in self.subscriptions if row[1] == id]
            self.subscriptions = [row for row in self.subscriptions if row[1] != id]
        return f"{{{id.upper()}}}"


def service_url(id):
    """The address of a service of PSM, for CUCM."""
    return f"http://testserver/ui/phone/service/{id}?name=#DEVICENAME#"


class FakeWebSocket:
    """One connection to Home Assistant: its first word, the token, then the answers, each with the number of its question."""

    def __init__(self, house):
        self.house, self.says, self.known = house, [{"type": "auth_required", "ha_version": "2026.12.4"}], False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_problem):
        pass

    async def recv(self):
        return json.dumps(self.says.pop(0))

    async def send(self, text):
        asked = json.loads(text)
        if not self.known:
            self.house.logins += 1
            self.known = asked == {"type": "auth", "access_token": self.house.token}
            self.says.append({"type": "auth_ok" if self.known else "auth_invalid", "message": "Invalid access token or password"})
            return
        answer = {"get_config": {"state": self.house.running}, "config/area_registry/list": self.house.areas,
                  "config/device_registry/list": self.house.devices, "config/entity_registry/list": self.house.entities,
                  "get_states": self.house.states_now()}.get(asked["type"])
        self.says.append({"id": asked["id"], "type": "result", **({"success": True, "result": answer} if answer is not None else {
            "success": False, "error": {"code": "unknown_command", "message": "Unknown command."}})})


class FakeHomeAssistant:
    """Answers in the place of Home Assistant: the states of a house, its rooms, and the orders."""

    def __init__(self):
        self.states = {}  # an entity -> [its state, its attributes]
        self.orders = []  # (the service, the entity)
        self.reads = 0
        self.status = {"GET": 200, "POST": 200}
        self.down = False  # no connection
        self.silent = False  # the orders are done without an answer
        self.stuck = set()  # the entities that obey no order
        self.does = {}  # a scene -> what it changes: {an entity: its state}
        self.token = "a-token"
        self.running = "RUNNING"
        self.areas, self.devices, self.entities = [], [], []  # the registries: none until a test has rooms
        self.logins = 0  # the tokens that were sent to the WebSocket
        self.wrong = 0  # those that HTTP refused
        self.connections = []  # the options of each one
        self.refuses = None  # what a connection raises
        for id, state, more in (
                ("light.living_ceiling", "on", {"friendly_name": "Living Room Ceiling"}),
                ("light.living_floor", "off", {"friendly_name": "Living Room Floor Lamp"}),
                ("light.living", "on", {"friendly_name": "Living Room", "entity_id": ["light.living_ceiling", "light.living_floor"]}),
                ("switch.living_tv", "off", {"friendly_name": "TV Outlet", "device_class": "outlet"}),
                ("fan.living", "unavailable", {"friendly_name": "Living Room Fan"}),
                ("sensor.living_temperature", "20.46", {"friendly_name": "Living Room Temperature", "unit_of_measurement": "°C",
                                                        "device_class": "temperature"}),
                ("scene.living_movie", "2026-12-31T20:04:00+00:00", {"friendly_name": "Living Room Movie", "entity_id": ["light.living_ceiling"]}),
                ("scene.living_reading", "unknown", {"friendly_name": "Living Room Reading",
                                                     "entity_id": ["light.living_floor", "light.living"]}),
                ("scene.leaving", "unknown", {"friendly_name": "Leaving", "entity_id": ["light.living", "lock.front"]}),
                ("scene.device", "unknown", {"friendly_name": "From a Device"}),
                ("lock.front", "locked", {"friendly_name": "Front Door"}),
                ("automation.night", "on", {"friendly_name": "Night"})):
            self.states[id] = [state, more]

    def states_now(self):
        return [{"entity_id": id, "state": state, "attributes": more, "last_changed": "", "context": {}}
                for id, (state, more) in self.states.items()]

    def connection(self, **options):
        """In the place of websockets.connect."""
        self.connections.append(options)
        if self.refuses:
            raise self.refuses
        if self.down:
            raise ConnectionRefusedError
        return FakeWebSocket(self)

    def area(self, id, name, **more):
        self.areas.append({"area_id": id, "name": name, "floor_id": None, "icon": None, "aliases": [], "labels": [],
                           "temperature_entity_id": None, "humidity_entity_id": None, **more})

    def add(self, id, name="", area="", state="off", /, *, number="", device=None, hidden=None, category=None, disabled=None, **attributes):
        """An entity with its entry in the registry. `number`: the one that it keeps when its entity ID changes."""
        self.entities.append({"id": number or f"n-{id}", "entity_id": id, "area_id": area or None, "device_id": device, "hidden_by": hidden,
                              "entity_category": category, "disabled_by": disabled, "platform": "test", "name": None})
        if not disabled:
            self.states[id] = [state, {"friendly_name": name or id, **attributes}]

    def entry(self, id):
        return next(one for one in self.entities if one["entity_id"] == id)

    def forget(self, id):
        """It is deleted in Home Assistant."""
        self.entities.remove(self.entry(id))
        self.states.pop(id, None)

    def __call__(self, request):
        assert request.url.host == "ha.example.net"
        if self.down:
            raise httpx.ConnectError("no route", request=request)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            self.wrong += 1
            return httpx.Response(401, text="401: Unauthorized")
        if self.status[request.method] not in (200, 500):
            return httpx.Response(self.status[request.method], text="no")
        if request.method == "GET":
            assert request.url.path == "/api/states"
            self.reads += 1
            return httpx.Response(200, json=self.states_now())
        place, entity = request.url.path.removeprefix("/api/services/"), json.loads(request.content)["entity_id"]
        self.orders.append((place, entity))
        for entity in entity if isinstance(entity, list) else [entity]:
            if entity not in self.states or entity in self.stuck or self.states[entity][0] == "unavailable":
                continue
            changes = self.does.get(entity, {}) if place == "scene/turn_on" else {entity: place.rpartition("_")[2]}
            if place == "scene/turn_on":
                changes = {entity: f"2027-01-01T12:00:{len(self.orders):02}+00:00", **changes}
            for id, state in changes.items():
                self.states[id][0] = state
        if self.silent:
            raise httpx.ReadTimeout("too long", request=request)
        return httpx.Response(self.status["POST"], json=[])


LIVING = Room("aaaa1111", "Salon", "living", "", (
    Line("scene.living_movie", "Living Room Movie", "Film", "movie", "start"),
    Line("scene.living_reading", "Living Room Reading", "Lecture", "reading", "start"),
    Line("light.living", "Living Room", "Tout éteindre", "off", "off")), (
    Line("light.living_ceiling", "Living Room Ceiling", "Plafond", "ceiling", "switch"),
    Line("light.living_floor", "Living Room Floor Lamp", "Lampadaire", "floor", "switch"),
    Line("switch.living_tv", "TV Outlet", "Télé", "tv"),
    Line("fan.living", "Living Room Fan", "Ventilateur", "fan", "switch"),
    Line("sensor.living_temperature", "Living Room Temperature", "Température", "temperature")))
KITCHEN = Room("bbbb2222", "Cuisine", "kitchen", "", (), (
    Line("light.living_floor", "Living Room Floor Lamp", "Plan de travail", "bulb", "switch"),))


def field(line, key):
    """The name of a field of a line, on the page of its room. `line`: its id: of what Home Assistant gave, its number there."""
    return f"{'scenes' if 'scene.' in line or line.startswith('all-lights') else 'devices'}-{short(line)}-{key}"


@pytest.fixture
def assistant():
    return FakeHomeAssistant()


@pytest.fixture
def home(state, server, fake):
    """A service with two rooms of the Home Assistant server that is set in Voice Apps. Returns what changes its rooms."""
    service = Service(name="Maison", template=TEMPLATE)
    id = state.store.save_service(with_rooms(service, ()), "bjones")
    state.store.allow(f"service:{id}", ADDRESS)

    def set_rooms(*rooms):
        state.store.save_service(with_rooms(state.store.catalog().services[id], [
            replace(room, server=room.server or fake.home) for room in rooms]), "bjones")

    set_rooms(LIVING, KITCHEN)
    return set_rooms


@pytest.fixture
def cucm():
    cucm = FakeCucm()
    yield cucm
    assert not cucm.wrong


@pytest.fixture
def fake():
    fake = FakeVoiceApps("voice-psm", phones=True, password=True, systems=True)
    for name, ip, model, protocol, locale, about in PHONES:
        fake.add_phone(name, ip, model=model, protocol=protocol, locale=locale, description=about)
    fake.home = fake.add_system("Home", "http://ha.example.net:8123")
    return fake


@pytest.fixture
def meteo():
    return FakeOpenMeteo()


@pytest.fixture
def eumetsat():
    return FakeEumetsat()


@pytest.fixture
def state(tmp_path, fake, meteo, eumetsat, cucm, assistant):
    config = Config(Path("config.toml"), tmp_path / "test.db", "/run/voice-psm/http.sock", f"{SITE}/ui")
    return State(config, Store(config.database), fake.client(), Weather(httpx.MockTransport(meteo)),
                 Satellite(httpx.MockTransport(eumetsat), now=lambda: eumetsat.now),
                 Cucm(config.phone_base_url, httpx.MockTransport(cucm)), HomeAssistant(httpx.MockTransport(assistant), assistant.connection))


@pytest.fixture
def server(state):
    """The service while it runs: it has read CUCM's phones. It asks nothing ahead of the phones, and reads no room by itself, else
    what is asked would depend on the moment: tests/test_ahead.py and tests/test_areas.py do."""
    async def nothing():
        pass

    state.ahead.watch = state.areas.watch = nothing
    with TestClient(create_app(state, Views(state)), base_url=SITE, headers={"X-Voice-Psm-Https": "1"},
                    follow_redirects=False) as client:
        while not (state.phones.ready and state.settings.ready and state.cucm.reading.at):
            client.get("/health")
        yield client


@pytest.fixture
def browser(server, fake):
    """An administrator who is logged in."""
    server.cookies.set(COOKIE, fake.log_in("bjones", "Bob Jones"))
    return server


class FakeEumetsat:
    """Answers in the place of EUMETSAT. Its clouds are gray; its borders, a cross in the middle."""

    def __init__(self):
        self.last = datetime(2026, 12, 30, 12, 10, tzinfo=UTC)
        self.now = datetime(2026, 12, 30, 12, 41, tzinfo=UTC)
        self.down = False
        self.missing = {}  # a time that has no picture -> the nearest one, that is given in its place
        self.asked = []  # the parameters

    def __call__(self, request):
        params = dict(request.url.params)
        assert request.url.host == "view.eumetsat.int" and params["service"] == "WMS"
        self.asked.append(params)
        if self.down:
            raise httpx.ConnectError("no route", request=request)
        if params["request"] == "GetCapabilities":
            return httpx.Response(200, headers={"content-type": "text/xml"}, text=(
                '<WMS_Capabilities><Dimension name="time" default="' + f"{self.last:%Y-%m-%dT%H:%M:%SZ}"
                '" units="ISO8601" nearestValue="1">2024-09-23T00:00:00.000Z/PT10M</Dimension></WMS_Capabilities>'))
        size, out = (int(params["width"]), int(params["height"])), io.BytesIO()
        if params["format"] == "image/png":
            lines = Image.new("RGBA", size, (0, 0, 0, 0))
            lines.paste((255, 255, 255, 255), (size[0] // 2 - 2, 0, size[0] // 2 + 2, size[1]))
            lines.save(out, "PNG")
        else:
            Image.new("RGB", size, (120, 120, 120)).save(out, "JPEG")
        given = self.missing.get(params.get("time", ""), "")
        return httpx.Response(200, content=out.getvalue(), headers={"content-type": params["format"], **(
            {"warning": f"99 Nearest value used: time={given} ISO8601 (mtg_fd:rgb_geocolour)"} if given else {})})

    @property
    def maps(self):
        """The times of the clouds that were asked for."""
        return [params["time"][11:16] for params in self.asked if "time" in params]


class PhoneSide:
    """A phone: it opens the addresses that it receives, through Apache's port 80."""

    def __init__(self, server, name, ip=""):
        self.server, self.name, self.ip = server, name, ip or ADDRESS[name]

    def open(self, address):
        """`address`: "menu/1", or a whole one that PSM wrote."""
        if address.startswith("http://"):
            place = urlsplit(address)
            assert place.netloc == "testserver" and place.path.startswith("/ui/phone/")
            address = f"{place.path.removeprefix('/ui/phone/')}?{place.query}"
        elif "?" not in address:
            address += f"?name={self.name}"
        return self.server.get(f"/phone/{address}", headers={"X-Forwarded-For": self.ip, "X-Voice-Psm-Https": "", "Cookie": ""})


@pytest.fixture
def phone(server):
    return lambda name, ip="": PhoneSide(server, name, ip)


def image_file(size=(298, 168), color=(200, 30, 30), kind="PNG"):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, kind)
    return out.getvalue()


def upload(browser, page, data, name="plan.png", **typed):
    """Save, on a page that takes a file."""
    _method, address, fields = page.form()
    typed = {key.replace("_", "-"): value for key, value in typed.items()}
    fields = [(key, value) for key, value in fields if key not in typed] + list(typed.items())
    form = {}
    for key, value in fields:
        form.setdefault(key, []).append(value)
    return read(browser.post(urlsplit(address).path, data=form, files={"picture": (name, data)}, headers=ORIGIN))
