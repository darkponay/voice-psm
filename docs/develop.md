# Work on PSM

PSM is a Python application (3.11 or later): Starlette and Jinja2 for the pages, Pillow for the pictures, httpx for
CUCM's AXL, the weather, the satellite and Home Assistant, websockets for the rooms of Home Assistant, SQLite for the
data. To create an application of your own:
[Create an application](https://github.com/darkponay/voice-apps/blob/main/docs/developers/README.md).

## Run the tests

From the repository's folder, with a clone of Voice Apps next to it:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ../voice-apps/client   # Voice Apps' library, from its clone
.venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

On Windows, the same with `.venv\Scripts\` in place of `.venv/bin/`.

- No test needs a network, a CUCM or a phone: `tests/conftest.py` plays the phones, CUCM's AXL, Open-Meteo, EUMETSAT
  and Home Assistant, and `voiceapps_client.testing` plays Voice Apps.
- `python tests/show_pages.py` shows the pages in the browser of your own computer, with made-up menus. Its first
  lines say how to see what a phone receives.
- `tests/test_docs_layout.py` checks the sections and the links of these documents. It is the same file in every
  application.

## The code

Voice Apps' library, `voiceapps_client`, draws the pages, does the login, and gives CUCM's phones. How to make a page:
[Voice Apps' rules for pages](https://github.com/darkponay/voice-apps/blob/main/docs/developers/pages.md). The
installation follows [its contract](https://github.com/darkponay/voice-apps/blob/main/docs/developers/contract.md).

| File in `src/voicepsm/` | What it does |
|---|---|
| `cli.py`, `config.py` | the commands; `config.toml` |
| `server.py` | the service: the settings, CUCM's phones, what a phone may open (`State.opened_by`), `/health` |
| `store.py` | the database, and what was chosen for a phone (`Catalog.opened_by`) |
| `cucm/services.py` | CUCM's phone services that open a service of PSM, the phones subscribed to them, the three writes |
| `cucm/axl.py` | the requests to CUCM's AXL, and the pause after a refused password (`Guard`) |
| `numbers.py` | the numbers of the menus and of the services in the addresses |
| `models.py` | what each phone model can show |
| `templates.py` | the templates of the services, their fields, and the pages of the weather (`VIEWS`) |
| `weather.py` | the questions to Open-Meteo |
| `satellite.py` | the questions to EUMETSAT, and the pictures that a phone may show |
| `rooms.py` | the rooms of a house and their lines, as they are kept; what a scene controls, which one is active |
| `homeassistant.py` | the questions and the orders to Home Assistant, over REST and WebSocket, and the pause after a refused token |
| `areas.py` | the rooms of Home Assistant as it has them: one reading a minute, kept in the database |
| `automatic.py` | what comes by itself in a room, and what an administrator changed there: `Rooms` puts both together |
| `drawing.py` | how a sign or an icon is drawn: a black edge, a few shades, at any size |
| `icons.py` | the icons of the house, with their states |
| `previews.py` | the screen of a phone that shows a page, from the XML that the phone receives: 7975, 7945, 7965, 7941, 7942, 7961 and 7962. No page of PSM uses it yet |
| `screens/` | for the previews: the backgrounds, the bars and the icons of the phones' own screens, one folder for each family; `letters/`, their letters already drawn, one picture for each use and size, and where each one is (`letters.json`) |
| `ahead.py` | which cities and which maps are asked before a phone does, every half minute |
| `pictures.py` | the pictures that are sent, those that PSM draws (the weather, the icons of the menus), and what it writes on those of the satellite |
| `sky.py` | the signs of the weather, by day and by night |
| `graphs.py` | the graphs of the weather |
| `phone/views.py` | the pages of the phones: who asks, and what this model receives |
| `phone/house.py` | the pages of a house, and what a press does |
| `phone/answers.py` | what they share: who asks, an address, an answer in Cisco's XML |
| `phone/xml.py` | Cisco's XML objects |
| `phone/texts.py` | PSM's own words on the phones, in four languages |
| `web/views.py` | the application's name, menus and table of contents of the online help, and the About page |
| `web/menus.py`, `web/services.py`, `web/phones.py`, `web/settings.py` | the pages of each menu |
| `web/rooms.py` | the rooms on the page of their service, the page of a room, Add Scenes and Add Devices |
| `web/automatic.py` | "Home Assistant Settings" on the page of a house, and the page Automatic Rooms |
| `web/cucm.py` | "CUCM Service" on the page of a service: its buttons and their questions |
| `web/common.py`, `web/templates/record.html` | what the pages of the menus, of the services and of the phones share: a table of fields, a file, the phones, the deletions |
| `web/templates/help/` | the online help, one template per topic |

`deploy/` has the installer, the systemd service, the two Apache files and the product file. `config.example.toml` is
the `config.toml` of a new installation.

Rules to keep:

- **Every page and every picture of a phone goes through `PhoneViews._guard`.** Only the icons do not.
- **Only what Cisco's guides say.** `models.py` and `phone/xml.py` hold no value from memory: name the guide next to a
  new one.
- **A page of a phone is always answered in HTTP 200 with an XML object**, the refusals too: a phone shows nothing
  useful for an HTTP error. A picture that is refused, and an address that PSM never gave, are a 404.
- **An address that was given stays good**: a phone may keep it for years. Never use a number again, never change a
  path.
- **Nothing of the phones goes to Open-Meteo or to EUMETSAT**, nor to another service.
- **A phone does not wait for a service outside**: `ahead.py` has it asked before, for the services that a phone may
  open, and for no other one.
- **No state of a house is asked ahead**: a phone shows those of the moment. Only the rooms are read before.
- **The rooms of a house come from `State.rooms`**, for the phones and for the pages: never from the fields of the
  service, which only have what was changed.
- **Only what differs from Home Assistant is kept** of a room that it fills (`automatic.changes_of`).
- **Nothing comes by itself that is not a light, its scene or a temperature**: the rest waits in "To Check", for an
  administrator. What a phone starts is checked again at the press.
- **The service of one room takes its room from its fields only**, never from the address.
- **Nothing of Home Assistant is in an address of a phone**: a line that acts has a key, good once, and the entity comes
  from the service. An order is sent once, and what the phone says of it is what Home Assistant shows after it.
- **No other kind of device without a decision**: `rooms.SWITCHED` says what a phone may switch, alone or with a scene.
- **No text smaller than `Model.letters`** on a picture, for any model: when the place is missing, show less. The tests
  measure each text of each page.
- **No icon of Cisco in what a phone receives**: those of `icons.py` are drawn by PSM. A new one is tried in color, in 4
  grays and at 36 points. Cisco's own pictures are in `screens/` only, for the previews. The phones' font files are not
  there: they are sold by other companies.
- **A preview is the phone's screen, not a drawing that looks like it.** Each number of `previews.py` was read in the
  firmware, measured on a real screen or, for a few, taken from the nearest model. Never change one to make a preview
  nicer, and never draw a model whose screen was not studied: it has no preview.
- **Ask Voice Apps for the phones, never CUCM.** It reads them once for every application. Only `cucm/services.py` asks
  CUCM, for what Voice Apps does not give: the phone services and their subscriptions.
- **A write in CUCM has its question before**, and goes through `Cucm._write`: CUCM is read just before and just after,
  and the write is sent once. Without an answer, it may be done: PSM says so, and never sends it again by itself.
- **Every request to CUCM goes through `Axl._send`**, which holds the pause after a refused password.
- **The database**: add a step at the end of `MIGRATIONS`, in `store.py`. Never change a step that was published.
- **A new template** is an entry of `TEMPLATES`, a branch in `PhoneViews.page`, and lines in
  [Use](use.md#add-a-service) and in [Reference](reference.md#what-a-phone-receives).
- **A new page of the weather** is an entry of `VIEWS`, its drawing, its text for the models without pictures (`LINES`),
  a step of `MIGRATIONS` that says whether the services that exist have it, and a place for its softkey: only four are
  seen at once on most models.
- **Every model**: a page that uses softkeys or a picture is tried on all of `MODELS`, as `tests/test_phone.py` does
  with the weather.
- **A new setting** is an entry of `DEFAULTS` (`server.py`), one `Field` in `web/settings.py`, and one line in
  [Reference](reference.md#settings). What it is for is written once, in the `help` of its `Field`: the online help
  shows it.

## Install by hand

To try a version that is not published, on a server with Voice Apps, as root, from a copy of the repository:

- `voice-apps-install --folder /root/voice-psm`: the same as from a link, with the copy of the previous version and
  the way back.
- `bash deploy/install.sh`: the installer alone, without them. With `--dry-run`, it says what each step would do, and
  changes nothing.

## Not tested

PSM was written from Cisco's documents, and tested with phones and a CUCM played by the tests. On a real Cisco 7975 in
French, these work: a menu with icons, a line opened with Select or with its number, the weather, its graphs, the
satellite pictures with five softkeys, their size and their colors, and the way back with "Exit". On a real Cisco 7925
in French, the weather, its graphs and the satellite work; it often gets lost with the icons of a menu, and receives
the list. On a real CUCM, these work: **Publish to CUCM**, with and without **On All Phones**, **Delete from CUCM** of a
service without subscriptions, and a 7975 subscribed there that opens the weather. To check with a real CUCM and real
phones:

- **The house**: three scenes were started on a real 7975, with a real Home Assistant. Not tried: the devices, how long
  a room takes to come with its icons, which a phone fetches one after the other at each page; the softkeys and the way
  back; where the key Back of the 8800 goes; the check mark of a scene of Philips Hue.
- **The rooms that Home Assistant fills**: the reading was written from the code of Home Assistant 2026.12 and tested
  with a server played by the tests. With a real one: the lists, "All off" in one order, a restart of Home Assistant.
- **The service of one room**, on a real phone.
- **CUCM**: **Update in CUCM**; **Delete from CUCM** of a service with subscriptions; a phone that only its
  subscription allows, and that opens the service just after it; a user logged in with Extension Mobility.
- **Each other model**: the size of its page, the icons, how fast a picture comes.
- **A menu on a picture**: the touch on a 7970, 7971, 7975 and IP Communicator; the numbers and the softkey **List**
  on the others.
- **Whole Width of the Screen** (`WindowMode="Wide"`), on the phones 7941 to 7975.
- **The pages of the weather**: the softkey of each page, at its place, on each model; the hours and the wind as texts
  on the small screens.
- **The pictures of the weather**: are the letters large enough, and the thin lines and the signs clear, on each screen?
- **The satellite**, on the other models: how fast its pictures come, where the zoom is when only four softkeys are
  seen, how the clouds and the scale look in few colors.
- **The refresh** of the weather, every 15 minutes, and of the satellite, every 10 minutes; what "Exit" goes back to
  after it.
- **The softkeys**: their places, and the length of their names in the four languages. The 8941, 8945, 8961, 9951 and
  9971 put their own "Exit" first, on the left.
- **The title of a page** on the 6921, 6941, 6945 and 6961, and **the letters** of another alphabet on the 7900.
- **The previews**: ten screens of a real 7975 in French were compared, drawn with the letters of its language, which
  are not in this repository: 0.02 % of the points compared differ visibly. The letters that are here are those of a
  phone in English, and no page of a 7975 in English was compared. Of the 7945 and 7965, two screens were compared, and
  of the 7941, eight pictures of Cisco's guide: none shows a menu of PSM. Nothing of the 7942, 7961 and 7962 was. Not
  seen on any phone: a name, a title or a message longer than its place, a text longer than the page, a picture larger
  than it, and how a 7941 turns the colors of an icon into grays.
- **The German and Spanish texts**, by somebody who speaks these languages.
