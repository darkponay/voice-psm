"""The settings file, the database, the command line, and what Apache and systemd receive."""

import json
import re
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image
from voiceapps_client import phones
from voiceapps_client.testing import FakeVoiceApps

from voicepsm import cli, satellite, weather
from voicepsm.config import ConfigError, load
from voicepsm.cucm import services
from voicepsm.server import DEFAULTS
from voicepsm.store import MIGRATIONS, Entry, Menu, NameTaken, NewPicture, Service, Store, StoreError
from voicepsm.templates import TEMPLATES
from voicepsm.web import settings
from voicepsm.web.views import NAME, NOTICE

ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / "config.example.toml"


def written(folder, old="", new=""):
    """The example of the settings file, with `old` replaced, and its database in `folder`."""
    text = EXAMPLE.read_text(encoding="utf-8").replace("/var/lib/voice-psm", folder.as_posix())
    assert old in text
    path = folder / "config.toml"
    path.write_text(text.replace(old, new), encoding="utf-8")
    return path


def test_the_example_of_the_settings_file_is_complete():
    config = load(EXAMPLE)
    assert config.admin_base_url == "https://svc.example.net/psm"
    assert config.phone_base_url == "http://svc.example.net/psm/phone"  # the phones: HTTP
    assert config.database.as_posix() == "/var/lib/voice-psm/voice-psm.db"


@pytest.mark.parametrize("old, new, reason", [
    ("listen_socket", "listen_soket", "web.listen_socket is missing, web.listen_soket is unknown"),
    ('"https://', '"http://', "must be an https address"),
    ("[web]", "[web", "config.toml: "),
])
def test_a_mistake_in_the_settings_file_is_said(tmp_path, capsys, old, new, reason):
    path = written(tmp_path, old, new)
    with pytest.raises(ConfigError, match=reason):
        load(path)
    assert cli.main(["--config", str(path), "settings"]) == 2 and "error: " in capsys.readouterr().err


def test_the_database_says_its_version_and_refuses_a_newer_one(tmp_path):
    path = tmp_path / "test.db"
    Store(path).set_settings({"weather.units": "f"})
    assert Store(path).settings() == {"weather.units": "f"}  # opened again: nothing is lost
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        db.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    with pytest.raises(StoreError, match="newer version"):
        Store(path)


def test_the_satellite_becomes_a_page_of_the_weather(tmp_path):
    """The database of the version 0.2.0, with a service of each kind."""
    path = tmp_path / "test.db"
    texas = {"id": 2, "name": "Paris", "region": "Texas", "country": "United States", "latitude": 33.66094, "longitude": -95.55551}
    lyon = {"id": 1, "name": "Lyon", "region": "", "country": "France", "latitude": 45.74846, "longitude": 4.84671}
    old = (("weather", {"city": "Lyon", "place": lyon}), ("satellite", {"city": "Lyon", "place": lyon, "around": "1000", "wide": True}),
           ("weather", {"city": "Paris", "place": texas}), ("text", {"text": "Hello"}))
    with closing(sqlite3.connect(path)) as db:
        for statement in MIGRATIONS[0]:
            db.execute(statement)
        for number, (template, fields) in enumerate(old, start=1):
            db.execute("INSERT INTO service (id, name, about, template, fields, set_at, set_by) VALUES (?, ?, 'About', ?, ?, '2026', 'bjones')",
                       (number, f"Service {number}", template, json.dumps(fields)))
            db.execute("INSERT INTO allowed (phone, service) VALUES ('SEP00005E005301', ?)", (number,))
        db.execute("PRAGMA user_version = 1")
        db.commit()
    catalog = Store(path).catalog()
    every = {"days": True, "hours": True, "wind": True, "satellite": True}
    alone = {"days": False, "hours": False, "wind": False, "satellite": True}
    first = {"around": "500", "wide": False}
    assert {number: (service.template, service.fields) for number, service in catalog.services.items()} == {
        1: ("weather", {**old[0][1], **every, **first}), 2: ("weather", {**old[1][1], **alone}),
        3: ("weather", {**old[2][1], **every, **first, "satellite": False}), 4: old[3]}  # the satellite does not see Texas
    assert {(s.about, s.set_at, s.set_by) for s in catalog.services.values()} == {("About", "2026", "bjones")}
    assert catalog.opened_by("SEP00005E005301") == {f"service:{number}" for number in range(1, 5)}
    for service in catalog.services.values():  # each one has the fields of its page, and nothing else
        template = TEMPLATES[service.template]
        assert set(service.fields) == {f.key for f in template.fields} | ({"place"} if template.city else set())
    assert Store(path).catalog() == catalog


def test_what_a_phone_may_open(tmp_path):
    store = Store(tmp_path / "test.db")
    text = store.save_service(Service(name="Text", template="text", fields={"text": "x"}), "bjones")
    other = store.save_service(Service(name="Other", template="text", fields={"text": "x"}), "bjones")
    first = store.save_menu(Menu(name="First"), "bjones")
    second = store.save_menu(Menu(name="Second", entries=(Entry("", f"menu:{first}"),)), "bjones")
    # The two menus open each other: PSM does not turn in circles.
    store.save_menu(Menu(first, "First", entries=(Entry("", f"menu:{second}"), Entry("", f"service:{text}"))), "bjones")
    store.allow(f"menu:{second}", ["sep00005e005301"])
    assert store.catalog().opened_by("SEP00005E005301") == {f"menu:{first}", f"menu:{second}", f"service:{text}"}
    assert store.catalog().opened_by("SEP00005E005302") == set() and store.catalog().get(f"service:{other}").name == "Other"
    store.delete([f"menu:{second}"], "bjones")
    assert store.catalog().allowed == {} and [e.opens for e in store.catalog().menus[first].entries] == [f"service:{text}"]
    with pytest.raises(NameTaken):
        store.save_menu(Menu(name="FIRST"), "bjones")


def test_a_picture_leaves_with_the_last_that_uses_it(tmp_path):
    store = Store(tmp_path / "test.db")
    one = store.save_menu(Menu(name="One", kind="picture"), "bjones", NewPicture("a.png", "image/png", 1, 1, b"a"))
    picture = store.catalog().menus[one].picture
    two = store.save_menu(Menu(name="Two", kind="picture", picture=picture), "bjones")
    store.delete([f"menu:{one}"], "bjones")
    assert store.picture(picture)[1] == b"a"
    store.delete([f"menu:{two}"], "bjones")
    assert store.picture(picture) is None


def test_the_commands(tmp_path, capsys, monkeypatch):
    fake = FakeVoiceApps("voice-psm")
    monkeypatch.setattr(cli, "VoiceApps", lambda key: fake.client())
    path = str(written(tmp_path))
    Store(tmp_path / "voice-psm.db").set_settings({"weather.key": "abc-123", "phones.language": "fr"})
    assert cli.main(["--config", path, "settings"]) == 0
    said = capsys.readouterr().out
    assert all(key in said for key in DEFAULTS) and "abc-123" not in said and "http://svc.example.net/psm/phone/" in said
    assert re.search(r"weather\.key +set\n", said) and re.search(r"weather\.units +c \(the default\)", said)
    assert cli.main(["--config", path, "check"]) == 0 and "Voice Apps answers" in capsys.readouterr().out
    fake.down = True
    assert cli.main(["--config", path, "check"]) == 1 and "systemctl status voice-apps" in capsys.readouterr().out


def test_the_product_file_says_what_the_pages_say():
    product = tomllib.loads((ROOT / "deploy" / "voice-apps" / "voice-psm.toml").read_text(encoding="utf-8"))
    text = json.dumps(product, ensure_ascii=False)
    assert NAME in text and NOTICE in text


def test_the_settings_of_the_page_are_those_of_the_service():
    assert [f.key for f in settings.FIELDS] == list(DEFAULTS)


def test_apache_waits_longer_than_a_phone_may():
    plain = (ROOT / "deploy" / "apache" / "voice-psm.conf").read_text(encoding="utf-8")
    longest = phones.ADDRESS_WAIT + 1 + services.PATIENCE + max(weather.TIMEOUT + 1, satellite.PHONE_WAIT)
    assert int(re.search(r"/phone/\S* timeout=([0-9]+)", plain)[1]) > longest + 2


def test_only_the_phones_pages_answer_over_http():
    plain = (ROOT / "deploy" / "apache" / "voice-psm.conf").read_text(encoding="utf-8")
    proxied = [line for line in plain.splitlines() if "ProxyPass" in line and not line.lstrip().startswith("#")]
    assert proxied and all("/phone/" in line for line in proxied)


def test_the_pictures_of_the_phones_are_installed_and_no_font_file_is_with_them():
    folder = ROOT / "src" / "voicepsm" / "screens"
    files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    assert {name.split("/")[0] for name in files - {"NOTICE.txt"}} == {"7925", "7941", "7945", "7975", "8800", "letters"}
    named = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["package-data"]["voicepsm"]
    assert {"screens/NOTICE.txt", "screens/*/*.png", "screens/letters/letters.json"} <= set(named)
    for name in files - {"NOTICE.txt", "letters/letters.json"}:
        assert re.fullmatch(r"\d{4}/\w+\.png|letters/[a-z]+-\d\dx\d\d\.png", name), name
        with Image.open(folder / name) as picture:
            picture.verify()
    size = {name: Image.open(folder / name).size for name in ("7975/Desktop.png", "7925/middle.png", "8800/wallpaper_cisco_blue.png")}
    assert size == {"7975/Desktop.png": (320, 216), "7925/middle.png": (176, 140), "8800/wallpaper_cisco_blue.png": (800, 480)}
