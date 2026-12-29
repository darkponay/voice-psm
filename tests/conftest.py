"""What the tests share: PSM as Apache, Voice Apps, CUCM's phones and Open-Meteo see it, without any of them."""

import io
from datetime import date, timedelta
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
from voicepsm.server import State, create_app
from voicepsm.store import Store
from voicepsm.weather import Weather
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
        return httpx.Response(200, json={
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
def state(tmp_path, fake, meteo):
    config = Config(Path("config.toml"), tmp_path / "test.db", "/run/voice-psm/http.sock", f"{SITE}/ui")
    return State(config, Store(config.database), fake.client(), Weather(httpx.MockTransport(meteo)))


@pytest.fixture
def server(state):
    """The service while it runs: it has read CUCM's phones."""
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
