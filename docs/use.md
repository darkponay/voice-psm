# Use PSM

The pages, what you do with them, then the commands of the server. The first menu is in [Set
up](setup.md#first-setup).

## The pages

Open `https://svc.example.net/psm/`, or choose "Phone Services Manager" in **Navigation**, then **Go**. The login is
[the one of every application of the server](https://github.com/darkponay/voice-apps/blob/main/docs/use.md#the-login).
The pages look and work like CUCM's own administration pages, in English. Each page has its help: **Help > This
Page**.

| Menu | What it is for |
|---|---|
| **System > Settings** | the weather and its units, the language of the phones whose locale PSM does not have |
| **Services > Menus** | the menus: their entries, the phones that may open them, their address |
| **Services > Services** | what the menus open: the weather of a city, a text, a picture |
| **Device > Phones** | CUCM's phones, and what each one may open |
| **Device > Phone Models** | what each model can show |
| **Help > Contents**, **Help > This Page** | the online help, in a window of its own |
| **Help > About** | the page that opens first: the version, the server, how many menus and services there are |

The **Status** box, at the top of each page, says what the last action did and what is wrong.

**Save** changes what the phones receive at once: they ask for a menu each time that they open it. Nothing is written
in CUCM, and no phone restarts.

Every administrator manages every menu and every service. Each change is logged with the administrator's user ID.

The pictures in these documents show made-up data, with simple icons in place of CUCM's.

## Add a service

1. Open **Services > Services** and click **Add New**.
2. Choose the template, then **Next**:

   | Template | What the phone shows |
   |---|---|
   | Weather | the weather of a city: now, today and the next three days |
   | Text | a text, 4000 characters at most |
   | Picture | a PNG or JPEG picture; the phones without pictures show the text that you type for them |

3. Type its **Name**: the phones show it at the top of the screen, and the menus use it when an entry has no text.
4. Fill in what the template asks for, then **Save**.

A city that several places have, such as Paris, is not guessed: the page shows the places, with their region and their
country. Choose one, then **Save** again. To correct this choice later, click **Choose another place with this name**
on the page of the service.

PSM keeps the whole picture. One that is larger than 1600 x 1200 points is reduced to this size. Each model receives
it at its own size, all of it, on white. With **Whole Width of the Screen**, it also covers the names of the lines, on
the models that can do it.

## Add a menu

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

A phone opens only what was chosen for it. There are two ways to choose:

- **From a menu or a service**: click **Add Phones** on its page, tick the phones, then **Add Selected**. To take one
  away, tick **Remove** next to it, then **Save**.
- **From a phone**: open it in **Device > Phones**, tick its menus and its services, then **Save**. The page also
  gives their addresses.

A menu opens all that it leads to: its services do not have to be chosen too.

## Put a menu on a phone

The address at the bottom of a menu's page, or of a service's, goes in an IP Phone Service of CUCM. Leave
`#DEVICENAME#` as it is: each phone writes its own name there. So the same address serves every phone.

In Cisco Unified CM Administration:

1. Open **Device > Device Settings > Phone Services** and click **Add New**.
2. Type a **Service Name**, and the address in **Service URL**. Choose "XML Service" in **Service Category**, and
   "Standard IP Phone Service" in **Service Type**. Tick **Enable**, then **Save**.
3. Open the phone's page. In **Related Links**, choose **Subscribe/Unsubscribe Services**, then **Go**: choose the
   service, then **Next**, **Subscribe** and **Save**.

The phone shows the service under its Services key. To have it on a key of its own too, give this service to a
**Service URL** button of the phone.

## Delete

**Delete**, on a page, and **Delete Selected**, on a list, ask first, and say what goes with it:

- the entries of the menus that open what you delete are deleted too;
- the phones chosen for it are forgotten;
- an IP Phone Service of CUCM that has its address stays: the phone then says that it was deleted.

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
