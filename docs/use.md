# Use PSM

The pages, what you do with them, then the commands of the server. The first service is in [Set
up](setup.md#first-setup).

## The pages

Open `https://svc.example.net/psm/`, or choose "Phone Services Manager" in **Navigation**, then **Go**. The login is
[the one of every application of the server](https://github.com/darkponay/voice-apps/blob/main/docs/use.md#the-login).
The pages look and work like CUCM's own administration pages, in English. Each page has its help: **Help > This
Page**.

| Menu | What it is for |
|---|---|
| **System > Settings** | the weather and its units, the satellite, the language of the phones whose locale PSM does not have |
| **Services > Menus** | the menus: their entries, the phones that may open them, their address |
| **Services > Services** | what the phones show: the weather of a city with its satellite picture, the rooms of a house, a text, a picture; each one in CUCM, and its phones |
| **Device > Phones** | CUCM's phones, and what each one may open |
| **Device > Phone Models** | what each model can show |
| **Help > Contents**, **Help > This Page** | the online help, in a window of its own |
| **Help > About** | the page that opens first: the version, the server, how many menus and services there are |

The **Status** box, at the top of each page, says what the last action did and what is wrong.

**Save** changes what the phones receive at once: they ask for a service each time that they open it. It writes nothing
in CUCM, and no phone restarts. Only the buttons of [CUCM Service](#publish-a-service-to-cucm) write there, and each one
asks first.

Every administrator manages every menu and every service. Each change is logged with the administrator's user ID.

The pictures in these documents show made-up data, with simple icons in place of CUCM's.

## Add a service

1. Open **Services > Services** and click **Add New**.
2. Choose the template, then **Next**:

   | Template | What the phone shows |
   |---|---|
   | Weather | the weather of a city: now and the next three days, its graphs, the clouds around it: [its pages](#the-pages-of-the-weather) |
   | Home Assistant | the rooms of a house, their scenes and their devices: [Add a house](#add-a-house) |
   | Text | a text, 4000 characters at most |
   | Picture | a PNG or JPEG picture; the phones without pictures show the text that you type for them |

3. Type its **Name**: CUCM has it too, and the phones show it in their list of services. They show it at the top of the
   screen too, where a picture may cover it.
4. Fill in what the template asks for, then **Save**.
5. Put it on the phones: [Publish a service to CUCM](#publish-a-service-to-cucm).

A city that several places have, such as Paris, is not guessed: the page shows the places, with their region and their
country. Choose one, then **Save** again. To correct this choice later, click **Choose another place with this name**
on the page of the service.

PSM keeps the whole picture. One that is larger than 1600 x 1200 points is reduced to this size. Each model receives
it at its own size, all of it, on white. With **Whole Width of the Screen**, it also covers the names of the lines, on
the models that can do it.

## Publish a service to CUCM

1. On the page of the service, in **CUCM Service**, click **Publish to CUCM**.
2. PSM shows what it is about to create: the name, the address, an XML Service under the phone's Services key, enabled.
   With a letter such as "é" in the name, it shows the **ASCII Service Name** too, for the phones that need it. **On
   All Phones** puts it on every phone, without a subscription. It is CUCM's Enterprise Subscription, which cannot
   change later: to change it, delete the service from CUCM and publish it again.
3. Click **Publish to CUCM**. No phone restarts.
4. [Subscribe the phones](#subscribe-the-phones), except with **On All Phones**: then only apply their configuration.

**CUCM Service** then has:

| Button | What it does |
|---|---|
| **Refresh** | reads CUCM's phone services and their subscriptions now. PSM does it by itself every 15 minutes |
| **Update in CUCM** | it is there when the name or the address in CUCM is no longer PSM's, as after you change the name of the service. It writes both in the phone service. Each subscription keeps its own copy of them: [After an update](#after-an-update) |
| **Delete from CUCM** | deletes the phone service and its subscriptions. The service stays in PSM. CUCM restarts at once the phones that are subscribed to it: the question says how many |

Before each write, PSM reads CUCM again: when something changed since the question, it writes nothing and says so. A
phone service that you made yourself in CUCM, with the **Service URL** of the page, is known as well.

### Subscribe the phones

In Cisco Unified CM Administration:

1. Open the phone's page. In **Related Links**, choose **Subscribe/Unsubscribe Services**, then **Go**: choose the
   service, then **Next**, **Subscribe** and **Save**. For many phones, use Bulk Administration.
2. Click **Apply Config**.

The phone shows the service under its Services key. To have it on a key of its own too, give this service to a
**Service URL** button of the phone.

A phone that is subscribed may open the service: do not choose it in PSM too. A new subscription works the first time
that the phone opens the service. When you take a subscription away, the phone can still open its address until PSM
reads CUCM again: within 15 minutes when CUCM answers, or now with **Refresh**. A phone that was chosen in PSM too, or
that has a menu with this service, keeps it: **Allowed By** says "PSM" for the first one.

For a user of Extension Mobility, subscribe the device profile: PSM lets the phone where this user is logged in open the
service.

### After an update

The phones that were already subscribed keep what their subscription says:

- The old name: they still show it. In CUCM, change **Service Name** in the subscription of each phone, then click
  **Apply Config**. **Update Subscriptions** does not change it.
- The old address: they still open it. In CUCM, click **Update Subscriptions** on the page of the phone service.
  CUCM then restarts all the phones that are subscribed to it: do it when nobody needs them. An address changes only
  with the name of the server, or when somebody changed it in CUCM.

## The pages of the weather

A weather service has four pages. **Pages on the Phones**, on the page of the service, says which ones the phones may
open:

| Tick | Softkey | What the phone shows |
|---|---|---|
| **Weather, Now and the Next Three Days** | **Weather** | the temperature now, the lowest and the highest of each day, the sky |
| **Graph of the Temperature and the Rain** | **Graph** | the next 48 hours: the temperature, with the rain and the snow under it |
| **Graph of the Wind** | **Wind** | the next 48 hours: the wind and its gusts |
| **Satellite Picture** | **Sat. Map** | the clouds around the city: [how it works](#the-satellite-picture) |

- The first page that is ticked opens first. Each of the others has its softkey, always at the same place. On a graph,
  this place leads back to the first page.
- The satellite picture needs its softkeys for the time and the zoom: one of them leads back to the first page, and
  the graphs are opened from there.
- A page that is not ticked has no softkey, and its address opens the first page. Without **Satellite Picture**, PSM
  asks nothing of EUMETSAT; with this page alone, it asks Open-Meteo for no forecast.
- The phones with two softkeys, such as the 7925, have the others under **Options**.
- The models without pictures show texts: a line for each day, or a line for now, then one every three hours. Their
  softkey is **Hours** in place of **Graph**. They have no satellite picture.

On the graphs, the nights are gray, and a day has its name where it begins. The hours are those of the city; the time
at the bottom of the page, the one of the forecast, is in the time zone of Voice Apps.

## The satellite picture

The weather satellite Meteosat makes a picture every ten minutes, and it is published about half an hour later. By
day, it shows the true colors. At night, it shows the clouds in infrared, above the lights of the cities. PSM puts the
city in the middle, with its name, the borders, the time of the picture and a scale in kilometers. The scale is right
around the city: on a picture of a continent, the same line covers more ground toward the equator, and less toward the
pole.

**Distance around the City**, on the page of the service, says what the phones show first: 500 km is a country such
as France. Then the softkeys of the phone change it:

| Softkey | What it does |
|---|---|
| **Earlier**, **Later** | the picture half an hour before, or after; six hours back at most |
| **Update** | in the place of **Later** on the last picture: is there a newer one? |
| **Weather** | back to the first page of the service, whose name it has: **Graph** or **Wind**, when the weather is not ticked. **Exit**, when the satellite picture is the only page |
| **Zoom +**, **Zoom -** | closer to the city, or further: from 125 to 2000 km on each side |

A model that shows four softkeys has the two last ones on its second page of softkeys.

A picture that stays on the screen gives way to the last one after ten minutes. The satellite is above the
equator, south of Ghana: it sees Europe but its far north, Africa, the Middle East, and a large part of South America.
For a city that it does not see, PSM asks you to untick **Satellite Picture**.

## Add a house

A service made from the template "Home Assistant" shows the rooms of the house. In a room, the first line opens its
scenes, and the devices follow. One service is enough for the whole house: only this one is published to CUCM.

**Before**, in Voice Apps Administration, add the Home Assistant server and its token: [The connected
systems](https://github.com/darkponay/voice-apps/blob/main/docs/use.md#the-connected-systems). PSM knows it within 30
seconds.

1. Open **Services > Services**, click **Add New**, choose "Home Assistant", then **Next**. Type a name, such as
   "House", then **Save**.
2. In **Rooms**, click **Add Room**. Type the name of the room, and choose its icon. With several Home Assistant
   servers, choose the one of this room. **Save**.
3. In **Scenes**, click **Add Scenes**. Tick the scenes of this room, then **Add Selected**.
4. In **Devices**, click **Add Devices**. Tick the lights, the other devices and the sensors, then **Add Selected**.
5. Correct what PSM proposes: the icon of each line, its text on the phone, its place. **Save**.
6. Do the same for the other rooms, then, on the page of the service, [publish it to CUCM](#publish-a-service-to-cucm).

![Room Configuration: a living room with two scenes, the line that switches everything off, and five devices](images/room.png)

- **To switch everything off with one line**, tick also a light in **Add Scenes**, or the light of Home Assistant that
  is the group of the room. Here, it is only switched off, and it stays after the scenes. The page names the lights of
  the group. Without a group in Home Assistant, make one there: a helper "Light group".
- **A switch, a fan or a toggle** is added with "Nothing" in **When Pressed**: the phones show its state, and switch
  nothing. It may be a gate or a heater. Choose "Switch On or Off" if the phones may do it.
- **A scene that also controls something else**, such as a lock, is not added. When Home Assistant does not say what a
  scene controls, PSM asks first: look at it in Home Assistant before you accept. A scene with a switch is added without
  a question: this switch may be a gate or a heater too.
- **A room without scenes** shows its devices at once.
- **To start from a room that exists**, click **Copy** on its page: its scenes and its devices are copied too.
- **To move the rooms or the lines**, type in **Order** the number of the place where each one goes, then **Save**.

Everybody who holds one of these phones controls the house, without a password. So choose the phones with care: with
**On All Phones**, it is every phone of CUCM.

### The house on a phone

![The icons of a house: each device off, on and not reached, the scenes with the active one, the rooms](images/house-icons.png)

| Softkey | What it does |
|---|---|
| **Select** | opens the room or the scenes, starts the scene, switches the device on or off. The number of the line does the same |
| **Update** | the states of the moment: a page that stays on the screen does not change by itself |
| **Back** | from the scenes to the room, from the room to the rooms. On the 8800, the key Back of the phone may go from the scenes to the rooms |
| **Exit** | on the rooms: leaves the service |

- **The icon of a device** says whether it is on or off. With a red cross, Home Assistant does not reach it. The
  phones without icons in their menus and those in black and white have a mark before the name: `[x]` on, `[  ]` off,
  `[?]` not available.
- **After a press**, the line at the bottom says what Home Assistant shows: "Floor lamp: on". The phone never asks for
  the opposite by itself: if somebody else switched the lamp on meanwhile, a press for "on" leaves it on.
- **A scene with a check mark** is the active one. Home Assistant knows it only for the scenes of Philips Hue, from its
  version 2026.10. For the others, the phone says "scene started".
- **"Press again"**: the first line is always the one that is selected on a new page. When it controls something, PSM
  does not obey a press that comes less than two seconds after the page. The phone says the same when its page is no
  longer the last one.

## Add a menu

![Menu Configuration: a menu with icons, its three entries, the phones that may open it and its address](images/menu.png)

1. Open **Services > Menus** and click **Add New**.
2. Type its **Name**, and a **Title on the Phone** if the phones must show another one.
3. Choose its **Kind**: "List", "List with Icons" or "Menu on a Picture".
4. For each entry, choose in **Opens** a service or another menu. **Text** is what the phone shows: empty, it is the
   name of what the entry opens.
5. Click **Save**. Three empty rows follow the last entry each time, for more.

- **To move entries**, type in **Order** the number of the place where each one goes, then **Save**. The others keep
  their order around them.
- **To take one away**, tick **Remove**, then **Save**. What it opens is not deleted.
- **A menu in a menu**: choose the other one in **Opens**. A phone that may open the first one may open all that it
  leads to.
- **To start from a menu that exists**, click **Copy** on its page: the entries and the picture are copied, not the
  phones.

### A menu on a picture

![Menu Configuration of a menu on a picture: the picture's file, and a zone for each of the three entries](images/menu-on-a-picture.png)

1. Choose the kind "Menu on a Picture", then **Save**: the page then has the field **Picture File**.
2. Choose the file, then **Save**.
3. Type the zone of each entry: its left, its top, its right and its bottom, in points of the picture, as in `20, 20,
   300, 200`. A drawing program shows these numbers when the mouse is on the picture. If PSM reduced your file, its
   page shows the new size: open the picture there, save it, and read the numbers on this one. Then **Save**.
4. Click the name of the picture: it opens with the zones and their numbers.

The 7970, 7971, 7975 and Cisco IP Communicator are touched on the picture. The other models that show pictures have
the number of each entry on it, and a softkey **List** that opens the entries with the same numbers. The rest shows
this list at once.

## Choose the phones

A phone opens the services that it is [subscribed to in CUCM](#subscribe-the-phones): there is nothing to choose for
them in PSM. Choose here the phones of a menu, and a phone that opens the address of a service in another way than by a
subscription:

- **From a menu or a service**: click **Add Phones** on its page, tick the phones, then **Add Selected**. To take one
  away, tick **Remove** next to it, then **Save**.
- **From a phone**: open it in **Device > Phones**, tick its menus and its services, then **Save**. The page also
  gives their addresses, and says what the phone is subscribed to in CUCM.

On the page of a service, **Allowed By** says why each phone may open it: "CUCM subscription", "PSM", or both. A
subscription has no **Remove**: take it away in CUCM.

A menu opens all that it leads to: its services do not have to be chosen too.

## Put a menu on a phone

A menu is not published to CUCM by PSM. The address at the bottom of its page goes in an IP Phone Service that you make.
Leave `#DEVICENAME#` as it is: each phone writes its own name there. So the same address serves every phone.

In Cisco Unified CM Administration:

1. Open **Device > Device Settings > Phone Services** and click **Add New**.
2. Type a **Service Name**, and the address in **Service URL**. Choose "XML Service" in **Service Category**, and
   "Standard IP Phone Service" in **Service Type**. Tick **Enable**, then **Save**.
3. [Subscribe the phone](#subscribe-the-phones) to this service, then choose the phone on the menu's page too: PSM does
   not read the subscriptions of the menus.

## Delete

**Delete**, on a page, and **Delete Selected**, on a list, ask first, and say what goes with it:

- the entries of the menus that open what you delete are deleted too;
- the phones chosen for it are forgotten;
- an IP Phone Service of CUCM that has its address stays: the phone then says that it was deleted. For a service, click
  **Delete from CUCM** first.

The number in an address is never given again: an old address never opens another menu.

## Commands

Run them on the server as the user `voice-psm`. As root, they refuse: a file of the database that belongs to root
could stop the service.

| Command | What it does |
|---|---|
| `voice-psm check` | tests the settings file, the login (Voice Apps) and the database; ends with 1 when the login does not answer |
| `voice-psm settings` | lists every setting and its value. It never prints Open-Meteo's key |
| `voice-psm serve` | the service itself: systemd runs it |

- `--config FILE`, before the command, names another settings file.
- A command ends with 2 when the settings file or the database cannot be used. It says why.
- No command changes a setting: the pages do.

For example: `sudo -u voice-psm voice-psm check`
