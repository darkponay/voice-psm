"""What the documentation and the online help say of the settings, the models, the messages and the commands is what the code
does. (The sections and the links of the documents: tests/test_docs_layout.py.)"""

import html
import re
import tomllib
from pathlib import Path

import voiceapps_client
from voiceapps_client import forms

from voicepsm import ahead, areas, cli, homeassistant, rooms, satellite, weather
from voicepsm.cucm import axl, services
from voicepsm.models import MODELS
from voicepsm.phone import house, texts, xml
from voicepsm.server import DEFAULTS
from voicepsm.templates import DISTANCES, TEMPLATES, VIEWS
from voicepsm.web import common, menus, settings
from voicepsm.web.phones import MODEL_COLUMNS, look_words, size_words

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
HELP = ROOT / "src" / "voicepsm" / "web" / "templates" / "help"


def flat(path):
    """As one line, without the marks of a template or of a document."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>|\{\{.*?\}\}|\{%.*?%\}|\*\*", "", path.read_text(encoding="utf-8"))))


def rows(document, title):
    """The rows of the tables of a section, their heads aside."""
    text = (DOCS / document).read_text(encoding="utf-8").split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]
    lines = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in text.split("\n")
             if line.lstrip().startswith("|")]
    marks = [i for i, row in enumerate(lines) if set("".join(row)) <= {"-"}]
    return [row for i, row in enumerate(lines) if i not in marks and i + 1 not in marks]


def test_the_reference_lists_every_setting_with_its_default():
    table = {row[1].strip("`"): row for row in rows("reference.md", "Settings")}
    assert list(table) == [f.key for f in settings.FIELDS]
    for f in settings.FIELDS:
        assert table[f.key][0] == f.label and table[f.key][2] == (forms.in_words(f, DEFAULTS[f.key]) or "empty"), f.key


def test_the_reference_lists_every_setting_of_the_file():
    file = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
    values = {f"{section}.{key}": value for section, keys in file.items() for key, value in keys.items()}
    assert {row[0].strip("`"): row[1].strip("`") for row in rows("reference.md", "Configuration file")} == values


def test_the_reference_lists_every_model():
    def yes(value):
        return "Yes" if value else "No"

    assert MODEL_COLUMNS == ("Models", "Menus and Texts", "Icons", "Pictures", "Menu on a Picture", "Size of a Page", "Colors")
    assert rows("reference.md", "The phone models") == [
        [", ".join(m.names), yes(m.menus), yes(m.icons), yes(m.pictures),
         "Touch" if m.touch else "Numbers, then the list" if m.pictures else "No, the list", size_words(m), look_words(m)] for m in MODELS]


def test_the_limits_are_the_ones_of_the_code():
    text = flat(DOCS / "reference.md")
    assert f"| Entries of a menu | {xml.MAX_ENTRIES}; {xml.MAX_RICH_ENTRIES} with icons or with zones |" in text
    assert f"{xml.LONGEST_NAME} characters; {xml.LONGEST_ZONE_NAME} on a picture" in text and f"{xml.LONGEST_TEXT} characters" in text
    assert f"{common.MOST_PHONES}: Device > Phones shows the others" in text
    assert (weather.FRESH_SECONDS, weather.OLDEST_SECONDS, weather.RETRY_SECONDS) == (30 * 60, 6 * 3600, 2 * 60)
    assert {v.key: v.refresh for v in VIEWS} == {"days": 900, "hours": 900, "wind": 900, "satellite": 600} and menus.EMPTY_ROWS == 3 and weather.HOURS == 48
    assert (satellite.FRESH_SECONDS, satellite.RETRY_SECONDS, satellite.SEEN) == (3 * 60, 60, 72)
    assert (satellite.EVERY.seconds, satellite.STEP.seconds, satellite.LAST_HOURS.seconds) == (600, 1800, 6 * 3600)
    assert (services.EVERY, services.RETRY, services.AGAIN, services.PATIENCE, axl.PAUSE) == (15 * 60, 60, 10, 5, 35 * 60)
    assert satellite.MOST_FOLLOWED == 60 and ahead.EVERY == 30 and len(DISTANCES) == 5
    assert (DISTANCES[0], DISTANCES[-1]) == (125, 2000)
    assert (f"{rooms.MOST_ROOMS} rooms; in a room, {rooms.MOST_SCENES} scenes and {rooms.MOST_DEVICES} devices. The text of a line has "
            f"{rooms.LONGEST_TEXT} characters. The phone shows {xml.LONGEST_NAME} characters of a line with its value, and {xml.LONGEST_TITLE} ") in text
    assert (house.TOO_SOON_SECONDS, house.LIST_SECONDS, homeassistant.PRESS_SECONDS, homeassistant.PATIENCE_SECONDS) == (2, 5, 5, 1.5)
    assert (homeassistant.KEPT_SECONDS, homeassistant.PAUSE_SECONDS, homeassistant.LONGEST) == (60, 300, 16 * 1024 * 1024)
    assert (areas.EVERY, homeassistant.ROOMS_SECONDS) == (60, 20)
    assert xml.MAX_ICONS == 10 and rooms.SWITCHED == ("light", "switch", "fan", "input_boolean")


def test_what_the_phones_say_is_explained():
    words = texts.TEXTS["en"]
    for page in (flat(DOCS / "troubleshoot.md"), flat(HELP / "troubleshooting.html")):
        for key in ("denied_title", "wait_title", "gone_title"):
            assert words[key] in page, key
        assert words["no_weather"].split(".")[0] in page and words["no_satellite"].split(".")[0] in page
    trouble = flat(DOCS / "troubleshoot.md")
    for key in ("denied", "empty", "no_picture"):
        assert f'"{words[key]}"' in trouble, key
    for key in ("no_rooms", "no_lines", "ha_down", "ha_refused", "ha_forbidden", "no_server", "press_again"):
        assert f'"{words[key]}"' in trouble, key
    for key in ("unsure", "lost", "maybe_started", "in_part", "unsafe"):
        assert f': {words[key]}"' in trouble, key
    for key in ("ha_down", "ha_refused", "ha_forbidden", "no_server", "unsure", "unsafe"):
        assert words[key] in flat(HELP / "troubleshooting.html"), key
    for key in ("starting", "no_address"):
        assert words[key].split(". ")[0] in trouble


def test_the_messages_quoted_are_in_the_code():
    library = Path(voiceapps_client.__file__).parent
    code = "".join(path.read_text(encoding="utf-8") for folder in (ROOT / "src", ROOT / "deploy", library)
                   for path in folder.rglob("*.*") if path.suffix in (".py", ".sh", ".html"))
    for text in ("it was not chosen for this phone", "and the phone is not subscribed to it in CUCM",
                 "and PSM does not know whether the phone is subscribed to it in CUCM", "CUCM is not set up yet in Voice Apps Administration",
                 "Voice Apps has not given PSM its account in CUCM yet", "CUCM refused the password of Voice Apps' account",
                 "Voice Apps' account in CUCM has not the role “Standard AXL API Access”", "CUCM does not answer to AXL (HTTP 404)",
                 "Nothing was written in CUCM.", "so PSM does not know whether it is done.", "was changed in CUCM since the page was shown",
                 "The phones that are subscribed to it are no longer those of the question", "opens a service with this number on another server",
                 "CUCM's phone services could not be read", "CUCM's phone services are read again", "is not the name of a phone", "which no longer exists", "Open-Meteo does not answer",
                 "Open-Meteo refuses the question", "EUMETSAT does not answer", "EUMETSAT refuses the question", "EUMETSAT answers again",
                 "The satellite does not see this city", "City could not be looked up.", "No place has this name.", "ip-mismatch", "shared-ip",
                 "not-registered", "unknown-device", "Open-Meteo answers again", "HTTPS only.", "Form refused (wrong origin).",
                 "This form was already sent, or its page is too old: nothing was done again.", "The list of CUCM's phones was not read yet",
                 "Voice Apps is not installed on this server: install it first", "correct this line, then install again",
                 "No Home Assistant server is set in Voice Apps Administration, System > Connected Systems.", "was not added: ", "it also controls ",
                 "Home Assistant does not say what these scenes control.", "Not in Home Assistant now", "Not available now",
                 "Automatic Rooms could not be turned on.", "did not give its rooms in ", "These ones have no place on the phones", "This room was called ",
                 "The room of this service no longer exists: its phones say so.", "Home Assistant changed the lines of this room while this page was open.",
                 ", whose room no longer exists", "did not give its rooms as Home Assistant does.",
                 " pressed the first line too soon after its list: nothing was sent", " is not started: ",
                 "voice-apps-update failed (above)", "The common login of this server does not answer"):
        assert text in code and text in flat(DOCS / "troubleshoot.md"), text


def test_every_command_is_in_the_documentation():
    assert {row[0].strip("`") for row in rows("use.md", "Commands")} == {f"voice-psm {name}" for name in cli.COMMANDS}


def test_the_templates_are_in_the_documentation():
    assert [row[0] for row in rows("use.md", "Add a service")] == [t.name for t in TEMPLATES.values()]


def test_what_is_in_bold_in_the_instructions_is_on_a_page():
    library = Path(voiceapps_client.__file__).parent
    on_pages = "".join(path.read_text(encoding="utf-8") for folder in (ROOT / "src", library)
                       for path in folder.rglob("*.*") if path.suffix in (".html", ".py"))
    menus_ = {"System > Settings", "Services > Menus", "Services > Services", "Device > Phones", "Device > Phone Models",
              "Help > Contents", "Help > This Page", "Help > About"}
    cucms = {"Device > Device Settings > Phone Services", "Service Name", "Service URL", "Service Category", "Service Type", "Enable",
             "Subscribe/Unsubscribe Services", "Subscribe", "System > Installed Applications", "Under the phone's Services key",
             "On a key of the phone", "System > General Settings", "Service URL", "Apply Config", "Update Subscriptions",
             "Voice Apps Administration", "Test Connection"}
    for name in ("use.md", "troubleshoot.md"):
        text = re.sub(r"\s+", " ", re.sub(r"```.*?```", "", (DOCS / name).read_text(encoding="utf-8"), flags=re.S))
        unknown = {b for b in re.findall(r"\*\*(.+?)\*\*", text) if b not in on_pages} - menus_ - cucms
        assert all(b.startswith(("To ", "A ", "The icon ", "The rooms ", "What ", "After a press", "Before", "From ", "Logged", "Never ", '"Press again"')) for b in unknown), (name, unknown)


def test_no_name_of_a_real_place_is_in_the_repository():
    """What is published names nobody's servers: only the names and the addresses that are reserved for examples."""
    private = re.compile(r"\b(?:10\.\d+\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+|192\.168\.\d+\.\d+)\b|\\Users\\")
    for path in ROOT.rglob("*"):
        if (path.is_file() and path.suffix in (".py", ".md", ".html", ".toml", ".conf", ".sh", ".service")
                and "notes" not in path.parts and path != Path(__file__)):
            assert not private.search(path.read_text(encoding="utf-8")), path
