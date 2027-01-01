# Reference of PSM

Where everything is, and how PSM behaves exactly. To do something: [Use](use.md). When something is wrong:
[Troubleshoot](troubleshoot.md).

## Settings

They are set on **System > Settings**, kept in the database, and used at once, without a restart.

| Field | Setting | Default | Values |
|---|---|---|---|
| Open-Meteo | `weather.on` | Enabled | "Disabled": nothing is sent to open-meteo.com, and the phones say that the weather is not available. No other city can be looked up, for the satellite either: the services that are saved keep theirs |
| Units | `weather.units` | Celsius | "Celsius", with millimeters and km/h; or "Fahrenheit", with inches and miles per hour |
| API Key | `weather.key` | empty | the key that Open-Meteo gives to its customers: 128 characters at most. Never shown again; **Delete the API Key** removes it |
| EUMETSAT | `satellite.on` | Enabled | "Disabled": nothing is sent to view.eumetsat.int, and the phones say that the picture is not available |
| Language of an Unknown Locale | `phones.language` | English | English, French, German or Spanish: for the phones whose User Locale is another one |

The connection to CUCM and its account, the Home Assistant servers and their tokens, the administrators and the time
zone are Voice Apps', the same for every application: **Navigation > Voice Apps Administration**. PSM takes a change
there within 30 seconds.

`voice-psm settings` lists every setting and its value.

## Configuration file

`/etc/voice-psm/config.toml` holds only what PSM needs before its database and its pages exist. The installer writes
it once, from `config.example.toml`, and never changes it afterwards. No password is in it. After a change by hand:
`systemctl restart voice-psm`.

| Setting | As installed | What it is |
|---|---|---|
| `database.path` | `/var/lib/voice-psm/voice-psm.db` | the database, an absolute path |
| `web.listen_socket` | `/run/voice-psm/http.sock` | the Unix socket where Apache reaches the service |
| `web.admin_base_url` | `https://svc.example.net/psm` | the address of the pages, with the name of your server. The origin of every form is checked against it. The phones' addresses are made from it |

- An unknown, misspelled or missing setting is an error, never ignored: the service does not start, and `voice-psm
  check` says why.
- **Another name for the server**: only when Voice Apps was installed again under this name (`voice-apps-update --host`
  prints it). Change it in `web.admin_base_url`, then install PSM again, with the same link. The addresses of the
  services and of the menus have the new name too: in CUCM, put the new one in the **Service URL** of each of their
  phone services, then click **Update Subscriptions** there, which restarts the phones that are subscribed. Do not
  delete these phone services: their subscriptions would go too.
- **Another folder for the database**: it must belong to the user `voice-psm`. The service may only write in
  `/var/lib/voice-psm`: allow the other folder with `systemctl edit voice-psm`, and the lines `[Service]` and
  `ReadWritePaths=/the/folder`.
- **Leave `web.listen_socket` as it is**: PSM's two Apache files name this socket, and each upgrade writes these files
  again.

## The phone models

What PSM sends to each model, from Cisco's guides for developers. An empty cell: the guides do not say.

| Models | Menus and Texts | Icons | Pictures | Menu on a Picture | Size of a Page | Colors |
|---|---|---|---|---|---|---|
| 6901, 6911 | No | No | No | No, the list | |  |
| 6921, 6961 | Yes | No | No | No, the list | 396 x 81 | Black and white |
| 6941, 6945 | Yes | No | No | No, the list | 396 x 162 | Black and white |
| 7811, 7821, 7841, 7861 | Yes | Yes | No | No, the list | | Black and white |
| 7832 | Yes | Yes | No | No, the list | | Grays |
| 7905, 7906, 7911, 7912, 7931 | Yes | No | No | No, the list | | Grays |
| 7921, 7925, 7926 | Yes | No | Yes | Numbers, then the list | 176 x 140 | Color, 16 bits |
| 7937 | Yes | No | No | No, the list | 255 x 128 | Grays, 2 bits |
| 7940, 7960 | Yes | No | No | No, the list | 133 x 65 | Grays, 2 bits |
| 7941, 7942, 7961, 7962 | Yes | Yes | Yes | Numbers, then the list | 298 x 144, wide 320 x 144 | Grays, 4 bits |
| 7945, 7965 | Yes | Yes | Yes | Numbers, then the list | 298 x 156, wide 320 x 156 | Color, 16 bits |
| 7970, 7971 | Yes | Yes | Yes | Touch | 298 x 168, wide 320 x 168 | Color, 12 bits |
| 7975 | Yes | Yes | Yes | Touch | 298 x 168, wide 320 x 168 | Color, 16 bits |
| IP Communicator | Yes | Yes | Yes | Touch | 298 x 168 | Color, 24 bits |
| 8811 | Yes | Yes | Yes | Numbers, then the list | 559 x 265 | Grays |
| 8821 | Yes | Yes | Yes | Numbers, then the list | 240 x 215 | Color, 24 bits |
| 8831 | Yes | No | No | No, the list | 396 x 162 | Black and white |
| 8832 | Yes | Yes | Yes | Numbers, then the list | 480 x 128 | Color, 24 bits |
| 8841, 8845, 8851, 8861, 8865 | Yes | Yes | Yes | Numbers, then the list | 559 x 265 | Color, 24 bits |
| 8875 | Yes | Yes | Yes | Numbers, then the list | 696 x 312 | Color, 24 bits |
| 8941, 8945, 8961, 9951, 9971 | Yes | Yes | Yes | Numbers, then the list | 498 x 289 | Color, 24 bits |
| 9821 | Yes | Yes | Yes | Numbers, then the list | 240 x 246 | Color, 24 bits |

- **A model that is not in the table** receives menus and texts, which almost all of them accept. PSM reads the model
  in CUCM: the number of "Cisco 7925G-EX" is 7925.
- **The icons of the 7921, 7925 and 7926**: Cisco's guides give them icons, PSM sends them the list. A real 7925 often
  gets lost when it fetches the icons of a menu: it opens nothing more for half a minute, then says "Connection
  failed".
- **Size of a Page**: in points, the part of the screen that a service has. "Wide": with **Whole Width of the
  Screen**.
- **The colors**: a picture is reduced to what the model shows, as Cisco's guide asks: a 7942 receives 16 grays, a
  7970 receives 16 tones of red, of green and of blue.
- **The letters**: every model shows those of ISO 8859-1, which has English, French, German and Spanish. PSM sends
  nothing else to the 6900, the 7900 and IP Communicator: it writes `oe` for `œ`, `Lódz` for `Łódź`, and `?` for
  a letter of another alphabet. The 7905, 7911, 7912, 7940, 7941, 7960, 7961, 7970 and 7971 receive every letter when
  their User Locale is of another language, such as Russian: Cisco's guide says that they show the letters of their
  locale. It does not name the others.
- **The title**: the 6921, 6941, 6945 and 6961 show the line at the bottom in place of the title. PSM sends them
  such a line only in a house, after a press or when something is wrong: it then hides the name of the room. The one of
  the weather is the last line of the text. A picture as large as the page covers the title,
  as on a 7975: that is why the weather has the name of its city on the drawing.

## The pages of the phones

They are at `http://svc.example.net/psm/phone/`, and each one has the name of the phone, `?name=SEP...`.

| Address | What it gives |
|---|---|
| `menu/1` | a menu. With `&list=1`, as a list, whatever its kind |
| `service/1` | a service; for the weather, the first of its pages. `&view=` gives another one: `days`, `hours`, `wind` or `satellite`; the first one again, if the service does not have it. For the satellite, `&at=202612301130` gives the picture of this time, in UTC, and `&around=250` this distance in kilometers |
| `service/2` | for a house, its rooms. `&room=1a2b3c4d` gives a room, and `&show=scenes` its scenes. `&press=` is a press on a line: [The house](#the-house) |
| `service/3` | for a service of one room, this room, and `&show=scenes` its scenes. `&room=` is ignored: the room is the one of the service |
| `picture/menu/1`, `picture/service/1` | the picture of a menu or of a service, for the phone's model |
| `icon/lamp` | an icon of the menus: the same for all, without a check |
| `icon/bulb.on.18` | an icon of a house: its kind, its state (`on`, `off`, `lost`, `active` or nothing), its side in points, 18 or 36. Without a check too |

### Which phone is answered

All of these, for the pages and for the pictures. The log says which one fails, the phone does not.

1. The request gives the name of a phone of CUCM that begins with `SEP`.
2. It comes from the IP address that CUCM shows for this phone, and that no other phone has. When CUCM said it more
   than a minute ago, Voice Apps asks again first. An address that CUCM gave more than an hour ago proves nothing.
   Phones that share one address, behind a NAT or an Expressway, are refused.
3. The phone is subscribed to this service in CUCM, as [PSM reads it](#the-services-in-cucm); or the menu or the service
   was chosen for this phone in PSM, or a menu that was chosen for it leads there.

### What a phone receives

| Kind of page | Models with pictures | The others |
|---|---|---|
| A list | the list | the same |
| A list with icons | the icons, with 32 entries at most; else the list. The 7921, 7925 and 7926: the list | the icons too when the model has them; else the list |
| A menu on a picture | the picture to touch, or the picture with numbers and the softkey **List** | the list |
| The weather | a drawing, with the name of the city | a text: a line for now and today, then one for each of the next three days |
| Its two graphs | the next 48 hours, drawn | a text: a line for now, then one every three hours, with the temperature and the rain until the next line; or with the wind and its gusts. When it rains at 3 °C (37 °F) or less, the text says "Rain, snow": Open-Meteo gives both as water |
| The satellite | the picture, with the borders, the city, the time and a scale | no softkey for it. "This phone does not show pictures." when the service has no other page |
| A house | the rooms, a room or its scenes, with icons; the 7921, 7925 and 7926: as a list, with a mark before the names, `[x]`, `[  ]` or `[?]` | the same list with its marks; the 7832: the icons |
| A text | the text | the same |
| A picture | the picture | the text typed for them |

- The weather and its graphs are asked for again every 15 minutes while they are on the screen, and the satellite every
  10 minutes. So is a page that says "not available now".
- The softkeys of the weather and of its graphs: 1, 2 and 4 open the other pages, in the order of the page of the
  service, and 3 is "Exit"; without another page, "Exit" is 1. On the satellite, 1 and 2 go back and forth in time, 3
  opens the first page, or is "Exit" when there is no other page, 4 and 5 are the zoom. A model that shows fewer of
  them puts the last ones behind a softkey of its own.
- A phone keeps a menu, and "Exit" comes back to it. It does not keep the services: "Exit" leaves them.
- **A house**: 1 is "Select", 2 is "Update" and 3 is "Back"; on the 7921, 7925 and 7926, "Back" is 2 and "Update" is 3.
  The rooms have "Exit" in the place of "Back", and no "Update"; the service of one room has "Exit" in the place of
  "Back" too. The phone keeps the rooms, and no other list of a
  house: these are true at one moment only. The 8811, 8832, 8841, 8845, 8851, 8861, 8865 and 8875
  receive icons of 36 points, the others of 18.
- **Ten different icons at most**: a phone refuses a page that has more. When a room needs more, each device has the
  ordinary icon of its kind, with its state, and each scene the same icon.

### Limits

| What | Limit |
|---|---|
| Entries of a menu | 100; 32 with icons or with zones |
| A name, a title | 32 characters |
| The text of an entry | 64 characters; 32 on a picture |
| The text of a service | 4000 characters |
| A house | 32 rooms; in a room, 32 scenes and 31 devices. The text of a line has 40 characters. The phone shows 64 characters of a line with its value, and 32 at the top and at the bottom: the name is cut, never the state or the value. The value of a sensor has 40 characters at most, with its unit |
| What Home Assistant answers | 16 MB |
| A picture that is sent | PNG or JPEG, 10 MB, 50 million points. It is kept at 1600 x 1200 points at most, with nothing but its points |
| Phones shown on the page of a menu or of a service | 100: **Device > Phones** shows the others, except the device profiles, which only CUCM shows |

## The services in CUCM

PSM knows a phone service of CUCM by its address: `http://`, the name of this server, `/psm/phone/service/` and the
number of the service. Its name does not count, and neither does who made it.

| What PSM reads in CUCM | When |
|---|---|
| The phone services, the subscriptions to those that open a service of PSM, and who is logged in with Extension Mobility on which phone (only when a device profile has one of these subscriptions) | every 15 minutes; with **Refresh**; before and after each write; when Voice Apps gives another account, address or certificate |
| The same | when a phone opens a service that it is not known to be subscribed to: every 10 seconds at most, for all the phones together. The phone waits 5 seconds at most |
| CUCM does not answer | what was read last stays, however old, also after a restart. PSM asks again after a minute. When it has never read this CUCM, a phone that nothing was chosen for in PSM sees "Not available now", and asks again by itself |
| CUCM refuses the password | nothing is sent for 35 minutes, then one request. Another password from Voice Apps is tried at once. `systemctl restart voice-psm` ends the pause, and sends the password once |

What a phone may then open:

- a service with an Enterprise Subscription: every phone;
- a service that the phone is subscribed to, or the device profile of the user who is logged in on it. The address that
  counts is the one that the subscription keeps: the phone opens this one;
- a phone service that is not enabled lets no phone in.

What PSM writes there, only when an administrator confirms it on the page of a service:

| Button | What is written |
|---|---|
| **Publish to CUCM** | a new phone service: **Service Name**, the name in PSM, with `'` for `"`, which CUCM refuses; **ASCII Service Name**, the same without its accents; **Service Description**, such as `PSM: service 1`; **Service URL**; "XML Service", "Standard IP Phone Service", enabled; **Enterprise Subscription**, if **On All Phones** is ticked |
| **Update in CUCM** | the two names and the **Service URL**, when they are not PSM's; the **Secure-Service URL** too, if it is not empty |
| **Delete from CUCM** | the phone service is deleted, and CUCM deletes its subscriptions |

PSM never writes a subscription, nor anything else of a phone.

## The weather

| What | When |
|---|---|
| The places that have a name | when a service is saved with another city, or when the other places with this name are asked for |
| The forecast of a place, with the values of its graphs | every 30 minutes, day and night, when a phone may open the weather of this city or one of its graphs: one question for all the phones. The phones get the last one, and do not wait |
| Open-Meteo does not answer | the last forecast stays, with its time, for 6 hours. It is asked again after 2 minutes. The forecasts are in memory only: PSM asks for them again after a restart |

Open-Meteo receives the name of the city, then its position, rounded to two decimals (about a kilometer), and the
address of this server: nothing of the phones or of their users. Its free offer is for a use that is not commercial,
with [its own limits](https://open-meteo.com/en/terms). With a key, PSM asks `customer-api.open-meteo.com`.

## The satellite

| What | When |
|---|---|
| The time of the last picture | every 3 minutes, day and night, when a phone that shows pictures may open the page **Satellite Picture** of a service |
| A picture | as soon as PSM knows that it is there, once for all the phones with the same size of page. The phones get those that PSM has, and do not wait |
| The borders | once for each map |
| After a restart, or for a new service | within half a minute after PSM knows that a phone may open it (a new subscription: once PSM has [read it in CUCM](#the-services-in-cucm)), the last pictures first, then those of the last six hours: about 20 seconds for one service |
| EUMETSAT does not answer | the last picture that PSM has of the same map stays, with its time, for 6 hours. It is asked again after a minute, then less and less often, every 10 minutes at the end. The pictures are in memory only: PSM asks for them again after a restart |

The pictures are those of Meteosat Third Generation, in the composition that EUMETSAT names GeoColour: one every 10
minutes. A phone goes back by half hours, to 6 hours before. The time on the picture is in the time zone of Voice
Apps. The page **Satellite Picture** is refused for a city that is more than 72 degrees away from the point under the
satellite, 0° N 0° E: further, the ground is seen from the side.

A map is a city, a distance and a size of page: a service with the satellite makes five of them for each size of page
of the phones that may open it. For five maps on a Cisco 7975, that is 720 pictures a day, about 25 MB, and 3 to 4 MB
of memory; on a Cisco 8845, two or three times more. PSM fetches 60 maps ahead at most, those that the phones show
first before the others. It asks for the others when a phone shows them: this phone waits, for a second or so.

EUMETSAT receives the limits of a map, whose middle is the city, rounded to one decimal (about ten kilometers), and
the address of this server: nothing of the phones or of their users. It asks for no key and no account. Its licence is
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): the phones show "EUMETSAT / NASA" at the bottom of the
page. The page **Help > About** has the whole sentence.

## The house

PSM asks Home Assistant over its REST interface: `GET /api/states`, and `POST /api/services/` for `turn_on` and
`turn_off`. The rooms come over its WebSocket interface, `/api/websocket`: the lists of its areas, its devices and its
entities, and the states. The servers and their tokens are those of Voice Apps. The user of the token needs no
administrator rights.

| What | When |
|---|---|
| The states of the house | each time that a phone opens a room or its scenes, and after each press. The phone waits 5 seconds at most |
| The same, for the pages of PSM | when the page of a room is opened; kept for a minute |
| The rooms, of the servers that are ticked in **Automatic Rooms** | every minute, in one connection that takes 20 seconds at most; with **Refresh**; when **Automatic Rooms** opens. The last reading is in the database: it stays when Home Assistant does not answer, and after a restart |
| An order | when a phone presses a line that controls something. It is sent once. PSM then looks at the states until they have changed, for a second and a half at most, and the phone shows them. All of it takes 5 seconds at most |
| Home Assistant refuses the token | nothing more is sent to this server until Voice Apps gives another token. With the same one, PSM asks again after 5 minutes; for a server that is ticked in **Automatic Rooms**, only after **Refresh**, for the phones too. When it only refuses the orders, the states are still asked for |
| The WebSocket is refused before the token is sent, by a proxy for example | only the rooms are not read, and PSM tries again every minute. The phones go on |

**What a phone can do** in a house:

- Switch on or off the lights, switches, fans and toggles (`input_boolean`) whose line says so. It asks for the
  opposite of what it showed, never for "the other state".
- Start the scenes of the room. Before each start, PSM reads what the scene controls, the groups opened: with anything
  else than lights, switches, fans and toggles, nothing is sent. When Home Assistant does not say it, the scene starts
  only if an administrator accepted it, or if it is one of a Philips Hue bridge.
- Switch off the lights of a line "Switch Off". "All the lights of the room" is one order, with the list of these lights
  as they were at the last reading.

**What Home Assistant fills**: PSM keeps its last reading apart from what an administrator changed, and puts both
together each time that a phone or a page asks for a room.

- A line is known by the identifier that Home Assistant gives to an entity for its whole life, not by its
  `light.name`: you may change this one there. Its text and its icon follow it to another room. Its place, its **When
  Pressed** and its removal belong to the room.
- What is in a room comes from the lists of Home Assistant, and not from its states: a restart there, or a device that
  does not answer, takes nothing away. An entity that is new waits for its first state.
- The area of an entity is its own; else the one of its device; else the one of the device that this one is a part of.
  Lights of no area that one single group holds are in the area of this group.
- A scene that came by itself, or that was accepted in **To Check**, is looked at again at each press: when it controls
  something else than it did, nothing is sent, until the next reading says where it belongs.
- Two rooms with the same name, of two servers: the second one has the name of its server too, as in "Office
  (Workshop)".

**A press** has a key in its address, which PSM makes for each line of each page. It is good once, for this phone, and
only in the last page that it received. So a phone that asks twice, or that goes back to an old page, switches nothing
again. The address does not name the device.

**The active scene** has a check mark when Home Assistant knows it: the Philips Hue integration has a list "Scene" for
each room since Home Assistant 2026.10, and the smart scenes of Hue say it themselves. The state of the other scenes is
only the time of their last start. When two scenes of a room have the same name, no check mark is shown.

## Files and folders

| Path | What it is |
|---|---|
| `/opt/voice-psm/src` | the code, owned by root |
| `/opt/voice-psm/venv` | its Python environment |
| `/usr/local/bin/voice-psm` | the command, a link into this environment |
| `/etc/voice-psm/config.toml` | the [configuration file](#configuration-file): root writes it, the group `voice-psm` reads it (mode 640) |
| `/var/lib/voice-psm/` | the folder of the database, for the user `voice-psm` only (mode 700) |
| `/var/lib/voice-psm/voice-psm.db`, `-wal`, `-shm` | the database: the menus, the services, their pictures, the phones chosen for them, the settings, the last reading of the rooms of Home Assistant, the last copy of what Voice Apps and CUCM gave: the account in CUCM with its password, the connected systems with their passwords and tokens, the phones, the phone services and their subscriptions |
| `/run/voice-psm/http.sock` | the socket where Apache reaches the service |
| `/run/voice-apps.d/voice-psm/apps.sock` | the socket where PSM asks Voice Apps who is logged in, and gets CUCM's settings and phones |
| `/etc/systemd/system/voice-psm.service` | the service |
| `/etc/voice-apps.d/voice-psm.toml` | the product file: Voice Apps reads it for the login, the **Navigation** menu, and PSM's rights to CUCM's phones (`cucm_phones`), to CUCM's account (`cucm_password`) and to the connected systems (`connected_systems`) |
| `/etc/apache2/svc.d/voice-psm.conf` | Apache, port 80: the pages of the phones; sends browsers to HTTPS |
| `/etc/apache2/svc-ssl.d/voice-psm-ssl.conf` | Apache, port 443: the pages |
| `/var/backups/voice-apps/voice-psm/` | Voice Apps' copy of the previous version and of its database |

`svc` is the first part of the server's name: `voice-apps-update --site` prints it. A file of Apache or a product file
that the installer replaced is kept next to it, as `.bak`.

**To copy the database yourself**, as root: `systemctl stop voice-psm`,
`cp -a /var/lib/voice-psm /root/voice-psm.saved`, then `systemctl start voice-psm`.

## Network

| From | To | Port | For |
|---|---|---|---|
| the administrators' browsers | this server | TCP 443 | the pages |
| the phones | this server | TCP 80 | the menus, the services, their pictures |
| this server | `geocoding-api.open-meteo.com` | TCP 443 | the cities of the weather and of the satellite |
| this server | `api.open-meteo.com`, or `customer-api.open-meteo.com` with a key | TCP 443 | the weather |
| this server | `view.eumetsat.int` | TCP 443 | the satellite |
| this server | each Home Assistant server of a room | the port of its address, often TCP 8123 | the rooms and the states of the house, the presses of the phones |
| this server | the CUCM publisher | TCP 8443 | AXL, for PSM and for Voice Apps; RisPort70, for Voice Apps |
| this server | GitHub and PyPI | TCP 443 | the installation and the upgrades only |

PSM never calls a phone: the phones call PSM.

## The service and Apache

- **The service** is `voice-psm.service`. It runs as the system user `voice-psm`, and starts at boot. Make your own
  changes with `systemctl edit voice-psm`: an upgrade replaces the file of the service itself.
- **Apache** receives the browsers and the phones, and gives `/psm/` to the service through its Unix socket. Only the
  group `voice-psm` can open this socket, and Apache's user, `www-data`, is in this group. So no other web application
  of the server should run as `www-data`.
- **Port 80** serves `/psm/phone/` only. The rest of `/psm/` is redirected to HTTPS.
- **To accept the networks of the phones only**, write a file of your own next to PSM's: `voice-psm.conf` shows its
  lines.
- **Without Voice Apps**, nobody can use the pages of PSM. The phones go on for an hour, with the addresses that CUCM
  gave last.

`/health` gives the state of the service in JSON. It is not published by Apache; on the server:

```bash
curl --unix-socket /run/voice-psm/http.sock http://localhost/health
```

| Key | What it says |
|---|---|
| `ready` | `true` when Voice Apps answers. Else `false`, with the HTTP status 503 |
| `login (voice-apps)` | "answers", "does not answer", or "not asked yet" |
| `CUCM's phones` | how many, how long ago Voice Apps gave them and their addresses, and what is wrong with it (`problems`) |
| `CUCM's phone services` | "no problem", or why PSM could not read them the last time |
| `weather` | "no problem", "off", or why Open-Meteo gave no answer the last time |
| `satellite` | the same, for EUMETSAT |
| `Home Assistant` | "no server", "no problem", or why each server gave no answer the last time |

## Passwords and security

- **The passwords**: Voice Apps gives PSM the password of its account in CUCM, and the passwords and the tokens of all
  its connected systems. You may give it Open-Meteo's key. They are in the database as they are, not encrypted: only the
  user `voice-psm` and root can read it. Whoever reads a copy of the database can read them: keep the backups as
  private. They are never shown on a page, never logged, and never printed by a command.
- **The token of Home Assistant can control the whole house**, the locks and the alarms too: Home Assistant has no
  smaller right, and a user without administrator rights has this one. It is still the one to choose, as it cannot
  change Home Assistant itself. Only PSM limits [what a phone can do](#the-house).
- **Nobody types a password on a phone**: whoever holds one that may open the house controls its lines. With a service
  of one room, and no other service or menu that opens the house, a phone controls this room only, whatever address it
  sends.
- **A password that CUCM refuses** counts toward locking the account, which every application shares. PSM then sends
  nothing for 35 minutes, unless it is restarted.
- **PSM never sees the password of an administrator.**
- **Between the phones and this server, nothing is encrypted**: the phones ask over HTTP. Somebody who listens to the
  network reads what the phones show.
- **A phone is known by its address**, which is not a password: somebody who takes the address of a phone on its
  network can open its menus, and switch the lights that it may switch. The checks are in [Which phone is answered](#which-phone-is-answered).
- **A picture that is sent is read and written again** before it is kept: nothing but its points stays, neither
  the place and the time that a camera writes, nor a comment.
- **Every administrator** manages every menu, every service and every phone, and may publish a service to CUCM or delete
  it there: PSM writes with Voice Apps' account, and its log has the administrator's user ID.
- **The applications share one address**, `https://svc.example.net`. A form of one is worth nothing in another. A page
  is refused if it did not come through Apache's HTTPS site.

## What the installer does

Voice Apps runs `deploy/install.sh`, as root. In this order:

1. It stops before any change if Voice Apps is missing or older than its version 1.5.0 (level 11:
   `voice-apps-update --require 11`), or if `/etc/voice-psm/config.toml` names another server.
2. It creates the system user `voice-psm`.
3. It copies the code to `/opt/voice-psm/src`. It installs Voice Apps' library and PSM in `/opt/voice-psm/venv`: their
   Python libraries come from PyPI. It links `/usr/local/bin/voice-psm`.
4. It writes `/etc/voice-psm/config.toml` for the server's name, which Voice Apps gives (`voice-apps-update --host`).
   A file already there is kept.
5. It installs `voice-psm.service`, enables it and restarts it. systemd makes the folder of the database.
6. It adds `www-data` to the group `voice-psm`, and writes the two Apache files. It restarts Apache only when these
   files or the group changed, after `apache2ctl configtest`. If Apache refuses the files, they are taken back.
7. It writes the product file, `/etc/voice-apps.d/voice-psm.toml`, and runs `voice-apps-update`: the login then knows
   PSM, and **Navigation** lists it.
8. It checks that the login answers (`voice-psm check`).

An Apache file or a product file that differs from PSM's is replaced, and kept as `.bak`.

It asks nothing. The Debian packages, Apache's modules, the two sites, their certificate and CUCM's images are Voice
Apps': this installer never changes them, nor the files of the other applications.
