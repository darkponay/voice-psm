# Troubleshoot PSM

What the phones, the pages and the installer say, why, and what to do. The commands are for the server, as root.

## First checks

The first line that fails says where to look.

```bash
systemctl status voice-psm --no-pager        # does the service run?
sudo -u voice-psm voice-psm check            # its settings file, the login, its database
curl --unix-socket /run/voice-psm/http.sock http://localhost/health   # its state: "ready", and what is wrong with CUCM
journalctl -u voice-psm -n 50 --no-pager     # its log, the last lines
systemctl status voice-apps --no-pager       # the login page of every application
```

When all is well, `check` shows this:

```
Settings file  /etc/voice-psm/config.toml: OK
Login          Voice Apps answers; CUCM publisher: cucm-pub.example.net
Database       /var/lib/voice-psm/voice-psm.db: OK
```

Without the command line: **System > Installed Applications**, on Voice Apps Administration, says whether PSM runs.

## On a phone

PSM's own sentences are in the language of the phone. Here they are in English.

| What the phone shows | Why | What to do |
|---|---|---|
| "Access denied", "This phone may not open this service." | The phone is not subscribed to this service in CUCM, and the service or the menu was not chosen for it in PSM; or the request does not come from the address that CUCM shows for it | The log says which: [Why a phone is refused](#why-a-phone-is-refused) |
| "Not available now", "The service is starting." | PSM has just started for the first time, and has no list of phones yet; or it has never read CUCM's phone services, and nothing was chosen for this phone in PSM | Wait a minute. If it stays: `CUCM's phone services`, in `/health`, says [what is wrong](#the-services-in-cucm); `sudo -u voice-apps voice-apps phones` says what is wrong, and [Voice Apps' table](https://github.com/darkponay/voice-apps/blob/main/docs/troubleshoot.md#the-phones-that-the-applications-ask-for) what to do |
| "Not available now", "CUCM does not say yet where this phone is." | CUCM does not answer Voice Apps, or has not yet | The same |
| "Deleted" | The IP Phone Service of CUCM has the address of a menu or of a service that was deleted | Delete it too, or give it another address |
| | It is the service of one room, and this room was removed, or deleted in Home Assistant, or its house was deleted | On the page of this service, choose another room |
| "Home Assistant does not answer", "Home Assistant refuses PSM", "This account may not command", "No Home Assistant server", at the bottom of a room | The phone shows the lines of the room without their states, or with those from before the press | [The house](#the-house) |
| "This service has no room yet.", "This room is empty." | No room, or no line, was added; or Home Assistant was never read, when it fills the rooms | [Add a house](use.md#add-a-house). **Last Answer**, in **Home Assistant Settings**, says why it was not read |
| "This menu is empty." | The menu has no entry | Add some: [Add a menu](use.md#add-a-menu) |
| "The weather is not available now." | Open-Meteo is off; or it does not answer, and PSM has no forecast of the last 6 hours for this city | [The weather](#the-weather). The phone asks again by itself every 15 minutes |
| "The satellite picture is not available now." | EUMETSAT is off; or it does not answer, and PSM has no picture of the last 6 hours for this city at this distance. Just after a restart, it may also be too early | [The satellite](#the-satellite). The phone asks again by itself every 10 minutes |
| "This phone does not show pictures." | The model has no pictures. A service "Picture" has no text for it | Type one in **Text without Pictures** |
| | A service "Weather" has the page **Satellite Picture** alone | Tick another page for it: they have texts for these models |
| The softkey of a page of the weather is not there | This page is not ticked on the page of the service; or it is the satellite, and the model has no pictures; or the phone shows the satellite, whose softkeys lead to the first page only | [The pages of the weather](use.md#the-pages-of-the-weather). The zoom of the satellite may be on the second page of the phone's softkeys |
| An error of the phone's own, such as "Host not found" or "XML Error" | The phone does not reach the server, or something else answers there | The next lines |

When it is an error of the phone's own:

1. Compare the address, in CUCM, with the one of the page of the service or of the menu. It begins with `http://`, not
   `https://`, and ends with `?name=#DEVICENAME#`.
2. The phone finds the server's name in its DNS: the phone's own network settings show which one it uses.
3. On the server, `tail -f /var/log/apache2/*access*.log` shows the request when the phone asks:
   `/psm/phone/service/...`, with the status 200. If no line comes, the request does not reach the server.

A list in the place of icons or of a picture is not an error: [What a phone
receives](reference.md#what-a-phone-receives).

### Why a phone is refused

`journalctl -u voice-psm | grep refused` shows a line for each refusal:

| End of the line | Why | What to do |
|---|---|---|
| "it was not chosen for this phone" | Neither this menu nor one that leads to it was chosen for this phone | [Choose the phones](use.md#choose-the-phones) |
| "... and the phone is not subscribed to it in CUCM" | It is a service, and PSM read CUCM a moment ago | [Subscribe the phone](use.md#subscribe-the-phones). If it is subscribed, look at the page of the service: the phone service may not be enabled, or have [another address](#the-services-in-cucm) |
| "... and PSM does not know whether the phone is subscribed to it in CUCM: ..." | CUCM does not answer PSM. The phones that it knew as subscribed go on | [The services in CUCM](#the-services-in-cucm) says what the last words mean |
| "is not the name of a phone" | The address does not end with `?name=#DEVICENAME#`, or it was opened in a browser | Correct the address |
| "unknown-device" | CUCM has no phone with this name, or it was added a few minutes ago | Wait 5 minutes for a new phone, then try again |
| "not-registered" | CUCM says that this phone is not registered | Look at the phone in CUCM |
| "ip-mismatch" | The request comes from another address than the phone's. The line gives it | A router, a proxy or a NAT between the phones and the server changes the address: let the phones reach the server directly |
| "shared-ip" | Several phones have the same address in CUCM: they are behind a NAT, or outside, behind an Expressway | The same. PSM is for the phones of the internal network |

## The services in CUCM

**CUCM Service**, on the page of a service, shows "Last Answer" when PSM could not read CUCM the last time. `CUCM's
phone services`, in `/health`, says the same.

| What you see | Why | What to do |
|---|---|---|
| "CUCM is not set up yet in Voice Apps Administration" | Voice Apps does not know CUCM yet | Set it up in **Voice Apps Administration** |
| "Voice Apps has not given PSM its account in CUCM yet" | Voice Apps has not answered PSM since PSM was installed or upgraded; or `/etc/voice-apps.d/voice-psm.toml` is not the one of its installer | `systemctl status voice-apps`. If it stays, [install PSM again](setup.md#install), with the same link |
| "CUCM refused the password of Voice Apps' account" | The password was changed in CUCM, or CUCM locked the account | Correct it in Voice Apps Administration: PSM takes it within 30 seconds. With the same password, PSM waits 35 minutes before it tries once more, so that CUCM does not lock the account. If it was locked, unlock it in CUCM first, then `systemctl restart voice-psm`: each restart sends the password once |
| "Voice Apps' account in CUCM has not the role “Standard AXL API Access”" | It misses this role, or has the one that only reads | [Before you begin](setup.md#before-you-begin) |
| "CUCM does not answer (...)" | The server does not reach the publisher on port 8443, or CUCM's certificate is not the one that Voice Apps knows. In parentheses, the kind of error | `sudo -u voice-apps voice-apps check` says more |
| "CUCM does not answer to AXL (HTTP 404)" | "Cisco AXL Web Service" is not activated on the publisher | Activate it in Cisco Unified Serviceability |
| "CUCM refused: ...", "Nothing was written in CUCM." | CUCM's own words | Correct what they say, then try again |
| "... so PSM does not know whether it is done." | CUCM took the request and did not answer | Wait a minute, click **Refresh**, and look at the page before you try again |
| "... was changed in CUCM since the page was shown", "The phones that are subscribed to it are no longer those of the question" | Somebody works in CUCM at the same time | Look at the page as it is now, then try again |
| **Not as in PSM** | The name or the address of the phone service is no longer PSM's | [Update in CUCM](use.md#publish-a-service-to-cucm) |
| **Old Address** | The subscription of these phones keeps the address that the phone service had before: they open something else | On the page of the phone service, in CUCM, click **Update Subscriptions**: CUCM restarts the phones that are subscribed to it |
| The phones still show the old name of the service | Each subscription keeps the name that the phone service had when the phone was subscribed | [After an update](use.md#after-an-update) |
| "... opens a service with this number on another server" | A phone service of CUCM has the address of a PSM under another name than the one of this server | It is another PSM: leave it. It is this one, by its IP address or an old name: put the **Service URL** of the page in its place, then click **Update Subscriptions**, which restarts the phones that are subscribed |

## The weather

**System > Settings** shows "Last Answer" when Open-Meteo gave none the last time. `weather`, in `/health`, says the
same.

| What you see | Why | What to do |
|---|---|---|
| "Open-Meteo does not answer (...)" | The server does not reach it. In parentheses, the kind of error | Let the server reach `api.open-meteo.com` and `geocoding-api.open-meteo.com`, port 443. With an **API Key**, `customer-api.open-meteo.com` in place of the first one. To test: `curl -I https://api.open-meteo.com/`, or the other name |
| "Open-Meteo refuses the question: ..." | Its own words follow: too many questions, or a key that is wrong | Correct or delete the **API Key** |
| "Open-Meteo's answer is not understood ..." | Something else answered in its place, such as a proxy; or it has a fault | Look at what `curl` receives from the server. PSM asks again after 2 minutes |
| "City could not be looked up. Open-Meteo is off: ..." | It is disabled | Enable it on **System > Settings**, or keep the city that is saved |
| "No place has this name." | Its list does not have it, or not in this language | Type the name alone, or in English |

## The satellite

**System > Settings** shows "Last Answer" when EUMETSAT gave none the last time. `satellite`, in `/health`, says the
same.

| What you see | Why | What to do |
|---|---|---|
| "EUMETSAT does not answer (...)" | The server does not reach it, or it is slow. In parentheses, the kind of error | Let the server reach `view.eumetsat.int`, port 443. To test: `curl -I https://view.eumetsat.int/` |
| "EUMETSAT refuses the question: HTTP ..." | It is being repaired, or it does not have this picture yet | Wait: PSM asks again |
| "EUMETSAT's answer is not ..." | Something else answered in its place, such as a proxy; or it has a fault | The same. If it stays, look at what `curl` receives from the server |
| "The satellite does not see this city: ..." | [It is too far from it](use.md#the-satellite-picture) | Untick **Satellite Picture**: the other pages have the weather of every city |
| The time on the picture is not the one of your clock | The satellite's pictures are published half an hour later. For a whole number of hours, it is the time zone | Set the time zone of the server in Voice Apps, **System > General Settings** |

## The house

`Home Assistant`, in `/health`, says what the last answer of each server was. So do the pages of the rooms.

At the bottom of a room, on the phone:

| What the phone shows | Why | What to do |
|---|---|---|
| "Home Assistant does not answer" | This server does not reach it, or it answers too slowly: PSM waits 5 seconds | In Voice Apps Administration, **Test Connection** on the page of this server says more: [Voice Apps' table](https://github.com/darkponay/voice-apps/blob/main/docs/troubleshoot.md#the-connected-systems) |
| "Home Assistant refuses PSM" | The token, or its user, was deleted in Home Assistant | Make another token, and type it in Voice Apps: PSM takes it within 30 seconds. With the same token, PSM asks again only after 5 minutes, or after **Refresh** when the server is ticked in **Automatic Rooms**: each refusal counts as a wrong login in Home Assistant. If the page of the room says "403 Forbidden", Home Assistant has banned this server after wrong tokens, and a new token changes nothing: take the address of this server out of the file `ip_bans.yaml` there, then restart Home Assistant |
| "This account may not command" | The user of the token may look and change nothing | Make another user in Home Assistant, without administrator rights, and type its token in Voice Apps |
| "No Home Assistant server" | The server of this room was deleted in Voice Apps | Open the page of the room, and choose another server |
| "Press again" | The press came less than two seconds after the page, on its first line; or the page was no longer the last one that the phone received | Press again. Nothing was sent |
| "Floor lamp: not confirmed" | Home Assistant did not show the new state within a second and a half, or did not answer | Press **Update**: some devices are slow. PSM never sends an order twice |
| "Floor lamp: not available" | Home Assistant does not reach this device, or no longer has it | Look at it in Home Assistant. If its identifier changed, add it again on the page of the room |
| "Movie: started, not confirmed" | Home Assistant started the scene, and did not say how it ended | Press **Update** |
| "Movie: perhaps in part", "All off: perhaps in part" | Home Assistant answered with an error: some lights may have changed | Its own log says which one failed |
| "Movie: refused by PSM" | The scene now controls something else than lights, switches, fans and toggles; or, in a room that Home Assistant fills, something more than when it came there; or Home Assistant no longer says what it controls | The page of the room says what. Take it out of the scene, or make a scene for the phones. A scene that does not say what it controls is accepted for one server: when the room goes to another one, take the scene out of the room, then add it again |
| The icon of a device is right, and the light is not | Home Assistant believes it: it is between Home Assistant and the device | Look at the device in Home Assistant |
| A scene has no check mark | Home Assistant does not know which scene is active, except for those of Philips Hue | [The house on a phone](use.md#the-house-on-a-phone) |
| All the lights have the same icon | The page would have more than ten different icons, which the phones refuse | [What a phone receives](reference.md#what-a-phone-receives) |

On the pages:

| What you see | Why | What to do |
|---|---|---|
| "Automatic Rooms could not be turned on. ..." | PSM could not read the rooms of this server. The reason follows | Correct it, then tick the server again |
| **Last Answer**, in **Home Assistant Settings** | The last reading of the rooms failed: the phones have the rooms as they were before | "does not give its rooms": the reason follows, and it is the same as "Home Assistant does not answer", above. "refuses the token": the same as "Home Assistant refuses PSM". Then click **Refresh** |
| "did not give its rooms in 20 seconds." | Home Assistant is slow, or is starting | Wait a minute, then click **Refresh** |
| A scene or a light of Home Assistant is not in its room | It is in **To Check**; or it is in no area; or it is hidden, or a setting of a device | [What comes by itself](use.md#what-comes-by-itself). **Add Scenes** and **Add Devices** have it |
| A scene that was on the phones is in **To Check** again | It now controls something more than when it was accepted | Look at the reason next to it, then tick it again or not |
| "These ones have no place on the phones" | The room has more than 32 scenes or 31 devices | Remove those that the phones do not need |
| "Not on the phones before this list has a scene" | These lights are only switched off there, which the first line never does | Nothing: they come back with the next scene. Or add one with **Add Scenes** |
| "This room was called ..., and is now ..." | The room of this service has another name | Change the name of the service if you want, then **Save**: the message goes. CUCM needs [Update in CUCM](use.md#publish-a-service-to-cucm) then |
| "The room of this service no longer exists: its phones say so." | It was removed in PSM, or deleted in Home Assistant | Choose another one, then **Save**; or delete the service |
| "Home Assistant changed the lines of this room while this page was open." | A light or a scene came or left since you opened the page | What you typed is still there: look at the lines, then click **Save** |
| "No Home Assistant server is set in Voice Apps Administration, System > Connected Systems." | Voice Apps has none, or PSM does not know it yet | Add it there, then wait 30 seconds |
| "... was not added: it also controls lock.front." | The phones may not start this scene | Take the lock out of the scene, or make a scene for the phones |
| "Home Assistant does not say what these scenes control." | The integration that made the scene does not give this list | Look at the scene in Home Assistant, then accept or not |
| "Not in Home Assistant now" | It was deleted there, or has another identifier | Remove this line, then add the device again |
| "Not available now" | Home Assistant does not reach the device | Look at it in Home Assistant |

## The pages do not open

| What you see | Why | What to do |
|---|---|---|
| The browser finds nothing at `https://svc.example.net/` | Apache or the server is stopped | `apache2ctl configtest`, then `systemctl restart apache2` |
| "The common login of this server does not answer" | Voice Apps' service is stopped: nobody can open the pages. The phones go on for an hour | `systemctl restart voice-apps`; its log: `journalctl -u voice-apps` |
| Apache's "Service Unavailable" at `/psm/` | PSM's service is stopped | `systemctl restart voice-psm`, then the first checks above |
| The login page comes back again and again | PSM's Apache file is not the one of its installer | [Install it again](setup.md#install), with the same link |
| "HTTPS only." | The request did not come through PSM's Apache file for HTTPS, or that file was changed | Open `https://svc.example.net/psm/`. If it stays, install it again, with the same link |
| "Form refused (wrong origin)." | The address in the browser is not the one of `web.admin_base_url`: another name, or the IP address | Open the pages with the server's exact name: `voice-apps-update --host` prints it |
| "This form was already sent, or its page is too old: nothing was done again." | A double click, or a page left open for long | Look at the page as it is now, then do it again if needed |
| "Request Entity Too Large" when a picture is sent | The file has more than 10 MB | Send a smaller one |
| Your password is refused, nobody can log in | The login page is Voice Apps' | [Its own table](https://github.com/darkponay/voice-apps/blob/main/docs/troubleshoot.md#nobody-can-log-in) |
| CUCM's images are missing | They are Voice Apps' | [Its own table](https://github.com/darkponay/voice-apps/blob/main/docs/troubleshoot.md#images-of-cucm) |

"The list of CUCM's phones was not read yet", on a page: Voice Apps gives this list. On the server,
`sudo -u voice-apps voice-apps phones` reads it now, and says what is wrong.

## Installation and upgrade

These messages are in the "Installation Log" of the page "Installation Status". `error:` says what stopped the
installation, `WARNING:` what is still to be done.

| What you see | Why | What to do |
|---|---|---|
| "Voice Apps is not installed on this server: install it first", "... needs Voice Apps level 11 or later: upgrade Voice Apps first" | Voice Apps is missing, or too old. Nothing was changed | [Upgrade Voice Apps](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md#upgrade), then install PSM again |
| "... does not hold admin_base_url = ...: correct this line, then install again" | The settings file names another server than Voice Apps does | Correct `web.admin_base_url` in `/etc/voice-psm/config.toml`, then install again |
| An error of `pip` | The server cannot download the Python libraries from PyPI | Let it reach `pypi.org` and `files.pythonhosted.org`, port 443, then install again |
| "Phone Services Manager did not start (above: the last lines of its log)" | The service stops by itself. The lines above this message say why | Correct it, then install again |
| "Apache refused Phone Services Manager's files (above): they were taken back" | Apache does not accept its configuration with PSM's two files. The other applications go on | The lines above this message name the file and the line. A file of your own in the same folder may be the cause |
| "Apache refuses its configuration (above), and Phone Services Manager's files are not the reason" | Another file of Apache is wrong | `apache2ctl configtest` names it. Correct it, then install again |
| "voice-apps-update failed (above)" | Voice Apps could not add PSM to the login and the menu | Correct what the lines above it say, then run `voice-apps-update` |
| `"voice-psm check" found a problem (above)` | It is installed, but Voice Apps' service is stopped, or does not know PSM yet | `systemctl status voice-apps`, then `voice-apps-update`, then the first checks above |

Refusals of a link, "Interrupted", the way back to the previous version:
[Voice Apps](https://github.com/darkponay/voice-apps/blob/main/docs/troubleshoot.md#installation-and-upgrade).

## Logs

```bash
journalctl -u voice-psm -f              # as it comes
journalctl -u voice-psm --since today   # today's
journalctl -u voice-psm | grep refused  # the phones that were refused, and why
journalctl -t voice-apps-install        # the installations and upgrades: who asked, how each one ended
```

**Logged**: each change with the administrator's user ID, in PSM and in CUCM, each phone that is refused, what fails.
The first time that a phone asks for a page, what it says of itself: its model, its screen.

**Never logged**: the password of Voice Apps' account in CUCM, the token of Home Assistant, Open-Meteo's key, the texts
and the pictures of the services.

| Line | Meaning |
|---|---|
| `bjones changed the menu 1 (House)` | an administrator saved it |
| `bjones: the service 1 (Weather in Lyon) is created in CUCM` | an administrator published it. In the same way: "changed", "deleted" |
| `deleting CUCM's phone service “Weather in Lyon” (...), subscriptions: 2` | what PSM is about to write in CUCM, just before the line above. In the same way: "creating", "changing" |
| `CUCM's phone services could not be read: ...` | [The services in CUCM](#the-services-in-cucm). It is written once, then `CUCM's phone services are read again` |
| `refused menu:1 to SEP00AA00000001: it was not chosen for this phone` | [Why a phone is refused](#why-a-phone-is-refused) |
| `SEP00AA00000001 asked for menu:1, which no longer exists` | an IP Phone Service of CUCM has an old address |
| `Open-Meteo does not answer (ConnectError)` | [The weather](#the-weather). It is written once, then `Open-Meteo answers again` |
| `SEP00AA00000001, room “Living Room”: on light.floor_lamp: on` | a press on a phone: what it asked for, then what Home Assistant shows |
| `SEP00AA00000001 pressed the first line too soon after its list: nothing was sent` | "Press again": [The house](#the-house) |
| `SEP00AA00000001 asked for the service 5, whose room no longer exists` | the service of one room, without its room: choose another one on its page |
| `“Home” did not give its rooms as Home Assistant does.` | something else answered, or this version of Home Assistant answers in another way. What was read before stays |
| `scene.movie is not started: it also controls lock.front` | "refused by PSM": [The house](#the-house) |
| `Home Assistant: “Home” does not answer: ...` | [The house](#the-house). It is written once, then `“Home” answers again` |
| `EUMETSAT does not answer (ConnectError)` | [The satellite](#the-satellite). It is written once, then `EUMETSAT answers again` |
