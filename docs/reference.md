# Reference of PSM

Where everything is, and how PSM behaves exactly. To do something: [Use](use.md). When something is wrong:
[Troubleshoot](troubleshoot.md).

## Settings

They are set on **System > Settings**, kept in the database, and used at once, without a restart.

| Field | Setting | Default | Values |
|---|---|---|---|
| Open-Meteo | `weather.on` | Enabled | "Disabled": nothing is sent to open-meteo.com, and the phones say that the weather is not available |
| Units | `weather.units` | Celsius | "Celsius" or "Fahrenheit" |
| API Key | `weather.key` | empty | the key that Open-Meteo gives to its customers: 128 characters at most. Never shown again; **Delete the API Key** removes it |
| Language of an Unknown Locale | `phones.language` | English | English, French, German or Spanish: for the phones whose User Locale is another one |

The connection to CUCM, the administrators and the time zone are Voice Apps', the same for every application:
**Navigation > Voice Apps Administration**. PSM takes a change there within 30 seconds.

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
- **Another name for the server**: only when Voice Apps was installed again under this name (`voice-apps-update
  --host` prints it). Change it in `web.admin_base_url`, then install PSM again, with the same link. The addresses of
  the menus have the new name too: change them in CUCM.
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
| 7921, 7925, 7926 | Yes | Yes | Yes | Numbers, then the list | 176 x 140 | Color, 16 bits |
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
- **Size of a Page**: in points, the part of the screen that a service has. "Wide": with **Whole Width of the
  Screen**.
- **The colors**: a picture is reduced to what the model shows, as Cisco's guide asks: a 7942 receives 16 grays, a
  7970 receives 16 tones of red, of green and of blue.
- **The letters**: every model shows those of ISO 8859-1, which has English, French, German and Spanish. PSM sends
  nothing else to the 6900, the 7900 and IP Communicator: it writes `oe` for `œ`, `Lódz` for `Łódź`, and `?` for
  a letter of another alphabet. The 7905, 7911, 7912, 7940, 7941, 7960, 7961, 7970 and 7971 receive every letter when
  their User Locale is of another language, such as Russian: Cisco's guide says that they show the letters of their
  locale. It does not name the others.
- **The title**: the 6921, 6941, 6945 and 6961 show the line at the bottom in place of the title. PSM sends them no
  such line: the one of the weather is the last line of the text.

## The pages of the phones

They are at `http://svc.example.net/psm/phone/`, and each one has the name of the phone, `?name=SEP...`.

| Address | What it gives |
|---|---|
| `menu/1` | a menu. With `&list=1`, as a list, whatever its kind |
| `service/1` | a service |
| `picture/menu/1`, `picture/service/1` | the picture of a menu or of a service, for the phone's model |
| `icon/lamp` | an icon of the menus: the same for all, without a check |

### Which phone is answered

All of these, for the pages and for the pictures. The log says which one fails, the phone does not.

1. The request gives the name of a phone of CUCM that begins with `SEP`.
2. It comes from the IP address that CUCM shows for this phone, and that no other phone has. When CUCM said it more
   than a minute ago, Voice Apps asks again first. An address that CUCM gave more than an hour ago proves nothing.
   Phones that share one address, behind a NAT or an Expressway, are refused.
3. The menu or the service was chosen for this phone, or a menu that was chosen for it leads there.

### What a phone receives

| Kind of page | Models with pictures | The others |
|---|---|---|
| A list | the list | the same |
| A list with icons | the icons, with 32 entries at most; else the list | the icons too when the model has them; else the list |
| A menu on a picture | the picture to touch, or the picture with numbers and the softkey **List** | the list |
| The weather | a drawing | a text: a line for now and today, then one for each of the next three days |
| A text | the text | the same |
| A picture | the picture | the text typed for them |

- The weather is asked for again every 15 minutes while it is on the screen. So is a page that says "not available
  now".
- A phone keeps a menu, and "Exit" comes back to it. It does not keep the services: "Exit" leaves them.

### Limits

| What | Limit |
|---|---|
| Entries of a menu | 100; 32 with icons or with zones |
| A name, a title | 32 characters |
| The text of an entry | 64 characters; 32 on a picture |
| The text of a service | 4000 characters |
| A picture that is sent | PNG or JPEG, 10 MB, 50 million points. It is kept at 1600 x 1200 points at most, with nothing but its points |
| Phones shown on the page of a menu | 100: **Device > Phones** shows the others |

## The weather

| What | When |
|---|---|
| The places that have a name | when a service is saved with another city, or when the other places with this name are asked for |
| The forecast of a place | when a phone asks, if the last one is more than 30 minutes old: one question for all the phones |
| Open-Meteo does not answer | the last forecast stays, with its time, for 6 hours. It is asked again after 2 minutes. The forecasts are in memory only: PSM has none after a restart |

Open-Meteo receives the name of the city, then its position, rounded to two decimals (about a kilometer), and the
address of this server: nothing of the phones or of their users. Its free offer is for a use that is not commercial,
with [its own limits](https://open-meteo.com/en/terms). With a key, PSM asks `customer-api.open-meteo.com`.

## Files and folders

| Path | What it is |
|---|---|
| `/opt/voice-psm/src` | the code, owned by root |
| `/opt/voice-psm/venv` | its Python environment |
| `/usr/local/bin/voice-psm` | the command, a link into this environment |
| `/etc/voice-psm/config.toml` | the [configuration file](#configuration-file): root writes it, the group `voice-psm` reads it (mode 640) |
| `/var/lib/voice-psm/` | the folder of the database, for the user `voice-psm` only (mode 700) |
| `/var/lib/voice-psm/voice-psm.db`, `-wal`, `-shm` | the database: the menus, the services, their pictures, the phones chosen for them, the settings, the last list of CUCM's phones |
| `/run/voice-psm/http.sock` | the socket where Apache reaches the service |
| `/run/voice-apps.d/voice-psm/apps.sock` | the socket where PSM asks Voice Apps who is logged in, and gets CUCM's settings and phones |
| `/etc/systemd/system/voice-psm.service` | the service |
| `/etc/voice-apps.d/voice-psm.toml` | the product file: Voice Apps reads it for the login, the **Navigation** menu, and PSM's right to CUCM's phones (`cucm_phones`) |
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
| this server | `api.open-meteo.com`, `geocoding-api.open-meteo.com`, `customer-api.open-meteo.com` with a key | TCP 443 | the weather |
| this server | the CUCM publisher | TCP 8443 | AXL and RisPort70, for Voice Apps |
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
| `weather` | "no problem", "off", or why Open-Meteo gave no answer the last time |

## Passwords and security

- **PSM has no password of its own**, but Open-Meteo's key if you give it one. This key is in the database as it is,
  not encrypted: only the user `voice-psm` and root can read it. It is never shown on a page, never logged, and never
  printed by a command.
- **PSM never sees the password of an administrator**, nor the one of Voice Apps' CUCM account.
- **Between the phones and this server, nothing is encrypted**: the phones ask over HTTP. Somebody who listens to the
  network reads what the phones show.
- **A phone is known by its address**, which is not a password: somebody who takes the address of a phone on its
  network can open its menus. The checks are in [Which phone is answered](#which-phone-is-answered).
- **A picture that is sent is read and written again** before it is kept: nothing but its points stays, neither
  the place and the time that a camera writes, nor a comment.
- **Every administrator** manages every menu, every service and every phone.
- **The applications share one address**, `https://svc.example.net`. A form of one is worth nothing in another. A page
  is refused if it did not come through Apache's HTTPS site.

## What the installer does

Voice Apps runs `deploy/install.sh`, as root. In this order:

1. It stops before any change if Voice Apps is missing or older than its version 1.4.1 (level 10:
   `voice-apps-update --require 10`), or if `/etc/voice-psm/config.toml` names another server.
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
