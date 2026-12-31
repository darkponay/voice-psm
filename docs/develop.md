# Work on PSM

PSM is a Python application (3.11 or later): Starlette and Jinja2 for the pages, Pillow for the pictures, httpx for
CUCM's AXL, the weather and the satellite, SQLite for the data. To create an application of your own: [Create an
application](https://github.com/darkponay/voice-apps/blob/main/docs/developers/README.md).

## Run the tests

From the repository's folder, with a clone of Voice Apps next to it:

```bash
python3 -m venv .venv
.venv/bin/pip install -e ../voice-apps/client   # Voice Apps' library, from its clone
.venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

On Windows, the same with `.venv\Scripts\` in place of `.venv/bin/`.

- No test needs a network, a CUCM or a phone: `tests/conftest.py` plays the phones, CUCM's AXL, Open-Meteo and EUMETSAT,
  and `voiceapps_client.testing` plays Voice Apps.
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
| `ahead.py` | which cities and which maps are asked before a phone does, every half minute |
| `pictures.py` | the pictures that are sent, those that PSM draws (the weather, the icons), and what it writes on those of the satellite |
| `graphs.py` | the graphs of the weather |
| `phone/views.py` | the pages of the phones: who asks, and what this model receives |
| `phone/xml.py` | Cisco's XML objects |
| `phone/texts.py` | PSM's own words on the phones, in four languages |
| `web/views.py` | the application's name, menus and table of contents of the online help, and the About page |
| `web/menus.py`, `web/services.py`, `web/phones.py`, `web/settings.py` | the pages of each menu |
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
the list. To check with real phones:

- **CUCM**: the reading of the phone services and of their subscriptions, **Publish to CUCM**, **Update in CUCM** and
  **Delete from CUCM**, on a real CUCM; a phone that opens a service just after its subscription; a user logged in with
  Extension Mobility.
- **Each other model**: the size of its page, the icons, how fast a picture comes.
- **A menu on a picture**: the touch on a 7970, 7971, 7975 and IP Communicator; the numbers and the softkey **List**
  on the others.
- **Whole Width of the Screen** (`WindowMode="Wide"`), on the phones 7941 to 7975.
- **The pages of the weather**: the softkey of each page, at its place, on each model; the hours and the wind as texts
  on the small screens.
- **The graphs of the weather**: are the thin lines and the small letters readable on each other screen?
- **The satellite**, on the other models: how fast its pictures come, where the zoom is when only four softkeys are
  seen, how the clouds and the scale look in few colors.
- **The refresh** of the weather, every 15 minutes, and of the satellite, every 10 minutes; what "Exit" goes back to
  after it.
- **The softkeys**: their places, and the length of their names in the four languages. The 8941, 8945, 8961, 9951 and
  9971 put their own "Exit" first, on the left.
- **The title of a page** on the 6921, 6941, 6945 and 6961, and **the letters** of another alphabet on the 7900.
- **The German and Spanish texts**, by somebody who speaks these languages.
