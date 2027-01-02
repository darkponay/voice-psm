# PSM

**Phone Services Manager**: PSM makes the menus and the services that Cisco IP phones show, and gives them to the
phones.

Not a Cisco product.

## What it is for

A Cisco IP phone shows menus, texts and pictures that a web server gives it, in Cisco's own XML. Each model takes them
in its own way: a 7975 has a color touch screen, a 7942 shows grays, a 7841 shows no picture. To write these pages by
hand, for every model, is long work.

With PSM, you fill in a service once on a web page, such as the weather of a city, and put it in CUCM with a click. Each
phone that you subscribe to it receives it in the richest form that its model can show.

It is for the administrator of a Cisco Unified Communications Manager (CUCM), at the office or at home.

![Service Configuration: the page of a service that is in CUCM, with the two phones subscribed to it](docs/images/service.png)

## What it does

- **Services made from templates**: the weather of a city with its graphs and the clouds that a satellite sees around
  it, the rooms of a house, one room alone, a text, a picture. The template is filled in once for each service: one for
  Lyon, another one for Paris, with the pages that you choose.
- **The house on the phones**: the rooms, and in each one the scenes of Home Assistant, then its devices. A press starts
  a scene or switches a light, and the icon of each device says whether it is on. Several Home Assistant servers may be
  used.
- **The rooms fill themselves**: PSM takes the rooms of Home Assistant with their scenes, their lights and their
  temperature, and follows what changes there. What you change in PSM stays. It asks before it adds a switch, or a scene
  that controls more than the lights of its room.
- **One room for one phone**: a service may show a single room, for a phone that must open no other.
- **From the page to the phones**: PSM creates the service in CUCM when you click the button. You subscribe the phones
  there, as to any other service, and they may open it: nothing else is to be chosen.
- **Menus**: a list, a list with icons, or a menu on a picture, such as the plan of a house whose rooms are touched.
- **Every model receives what it can show**: the size of the picture, its colors, icons or none. A phone without
  pictures gets a menu as a list, and the weather as texts, every three hours too; it does not show the satellite.
- **The phones' languages**: PSM's own texts are in English, French, German or Spanish, as CUCM says of each phone.
- **Each phone opens only what it is subscribed to in CUCM, or what was chosen for it in PSM**, and only from the
  address that CUCM shows for it.
- **An address that never changes**: the phone shows the service under its Services key, or on a key of its own.

![The same two things on two phones: the weather and the plan of a house, on a color touch screen and on a cordless
phone](docs/images/on-the-phones.png)

## What it does not do

- It subscribes no phone: you do, in CUCM. PSM only writes its own services there, and only when you click a button.
- It does not show on its pages what a phone will look like: open the menu on a phone to see it.
- It has no users or roles of its own: CUCM decides who is an administrator, and every administrator has every right.
- It does not protect a service by a password: a person who holds the phone opens what the phone may open, and switches
  the lights that it may switch.
- It offers no lock, no shutter, no alarm and no camera, and refuses a scene that says it controls one. But a switch of
  Home Assistant may be a gate or a heater, alone or in a scene; and a scene that does not say what it controls starts
  once an administrator accepted it. Look at them before you add them.
- It encrypts nothing between the phones and this server: put no secret in a service.

## How it works

```
administrator's browser ── HTTPS ── Apache ── PSM ── Voice Apps (login, CUCM's phones) ── CUCM publisher
                                      │        ├── AXL ── CUCM publisher (its phone services, their subscriptions)
        phones ── HTTP, port 80 ──────┘        ├── HTTPS ── Open-Meteo (the weather), EUMETSAT (the satellite)
                                               └── HTTP or HTTPS ── Home Assistant (the house)
```

A phone asks for a page with its own name. PSM looks at three things: is it a phone of CUCM, does the request come
from the address that CUCM shows for it, and is it subscribed to this service. Then it writes the page for its model and
its language.

Voice Apps reads CUCM's phones once for all its applications. PSM reads the phone services and their subscriptions
itself, every 15 minutes, and at once when a phone that it does not know as subscribed opens a service.

The weather and the satellite pictures of the services that a phone may open are fetched ahead: the phone does not
wait for the services outside. The rooms of Home Assistant are read every minute, and the states of a room at the
moment when a phone opens it: what it shows is true now.

It is installed by [Voice Apps](https://github.com/darkponay/voice-apps), next to the other applications of the same
server, and shares their login page and their menu.

## Documentation

| You want to | Read |
|---|---|
| install it, put a first service on a phone, upgrade it, remove it | [Set up](docs/setup.md) |
| work with its pages and its commands | [Use](docs/use.md) |
| find what is wrong, and correct it | [Troubleshoot](docs/troubleshoot.md) |
| look up a setting, a phone model, a file, what the installer does | [Reference](docs/reference.md) |
| work on its code | [Develop](docs/develop.md) |

The pages have their own help: **Help > Contents**, and **Help > This Page**.

The weather comes from [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), and the places from
[GeoNames](https://www.geonames.org/). The satellite pictures contain modified [EUMETSAT](https://www.eumetsat.int/)
Meteosat GeoColour data and NASA Black Marble (CC BY 4.0). The letters of the pictures are Liberation Sans (SIL Open
Font License 1.1). The backgrounds, the icons and the letters of the phones' own screens, in
`src/voicepsm/screens`, belong to Cisco Systems, Inc. and to Bitstream Inc.:
[what they are](src/voicepsm/screens/NOTICE.txt).

## Status

> PSM 0.6.0. It was written from Cisco's guides for developers, and tested with phones and a CUCM played by the tests.
> Of the real phones, only a Cisco 7975 and a 7925 have opened the weather, its graphs and the satellite pictures. On a
> real CUCM, a service was published, deleted, and opened by a 7975 subscribed to it. Of a house, only three scenes were
> started, on a real 7975 with a real Home Assistant; the rooms that Home Assistant fills and the service of one room
> were not tried: read [what was not tested](docs/develop.md#not-tested) before you count on it.
