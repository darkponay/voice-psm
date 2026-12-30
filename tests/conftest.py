"""What the tests share: PSM as Apache, Voice Apps, CUCM's phones and Open-Meteo see it, without any of them."""

import io
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from PIL import Image
from starlette.testclient import TestClient
from voiceapps_client import COOKIE
from voiceapps_client.reading import read
from voiceapps_client.testing import FakeVoiceApps

from voicepsm.config import Config
from voicepsm.satellite import Satellite
from voicepsm.server import State, create_app
from voicepsm.store import Service, Store
from voicepsm.templates import VIEWS
from voicepsm.weather import Place, Weather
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


@pytest.fixture
def fake():
    fake = FakeVoiceApps("voice-psm", phones=True)
    for name, ip, model, protocol, locale, about in PHONES:
        fake.add_phone(name, ip, model=model, protocol=protocol, locale=locale, description=about)
    return fake


@pytest.fixture
def meteo():
    return FakeOpenMeteo()


@pytest.fixture
def eumetsat():
    return FakeEumetsat()


@pytest.fixture
def state(tmp_path, fake, meteo, eumetsat):
    config = Config(Path("config.toml"), tmp_path / "test.db", "/run/voice-psm/http.sock", f"{SITE}/ui")
    return State(config, Store(config.database), fake.client(), Weather(httpx.MockTransport(meteo)),
                 Satellite(httpx.MockTransport(eumetsat), now=lambda: eumetsat.now))


@pytest.fixture
def server(state):
    """The service while it runs: it has read CUCM's phones. It asks nothing ahead of the phones, else what is asked would
    depend on the moment: tests/test_ahead.py does."""
    async def nothing():
        pass

    state.ahead.watch = nothing
    with TestClient(create_app(state, Views(state)), base_url=SITE, headers={"X-Voice-Psm-Https": "1"},
                    follow_redirects=False) as client:
        while not (state.phones.ready and state.settings.ready):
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
