# Set up PSM

In this order: install it, add a service, add a menu, choose a phone, then give the phone the address of the menu.

The examples use `svc.example.net` for the server. Put your own name in its place.

## Before you begin

- Voice Apps is installed on the server and set up:
  https://github.com/darkponay/voice-apps, version 1.4.1 or later (its
  [Set up](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md)).
- Voice Apps' account in CUCM has the three roles that PSM needs to know where the phones are: "Standard AXL API
  Access", "Standard CCM Admin Users" and "Standard SERVICEABILITY Read Only". "SOAP - Real-Time Service APIs" runs on
  the publisher. Both are in [Voice Apps' CUCM
  setup](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md#cucm-setup). Without them, no phone gets its
  menus.
- The server reaches the Internet over HTTPS: GitHub (this repository), `pypi.org` and `files.pythonhosted.org`
  (Python's libraries). For the cities of the weather and of the satellite, also `geocoding-api.open-meteo.com`. For
  the weather, `api.open-meteo.com`, or `customer-api.open-meteo.com` with an API Key of Open-Meteo. For the
  satellite, `view.eumetsat.int`.
- The phones reach the server on port 80, and find its name in the DNS.
- The phones keep their own address up to this server. When a router or a proxy puts another one in its place, PSM
  refuses them.
- In CUCM, an account that may add an IP Phone Service and subscribe a phone to it. PSM itself changes nothing in
  CUCM.

## Install

1. Open Voice Apps Administration, `https://svc.example.net/voice-apps/`, then **Software Upgrades >
   Install/Upgrade**.
2. Paste this link, then **Next**:

   `https://github.com/darkponay/voice-psm`

3. The page says what it found. Click **Install**, and wait for "Installation Status" to say "Installation successful:
   Phone Services Manager 0.3.1 is installed and running." (with the version you install). You may leave the page
   meanwhile: the installation goes on.

It takes a minute or two. Apache restarts at the end: every application of the server is unreachable for a few
seconds.

PSM is then in the **Navigation** menu, as "Phone Services Manager". Nothing else is to be done on the server, and
nothing is asked: the host's name, the login, the administrators, the connection to CUCM and the time zone are Voice
Apps'.

The same on the server's command line, as root: `voice-apps-install https://github.com/darkponay/voice-psm`

(What the installer does: [reference](reference.md#what-the-installer-does). By hand, for development:
[develop](develop.md#install-by-hand).)

## First setup

1. Open `https://svc.example.net/`, choose "Phone Services Manager" in **Navigation**, and log in with your CUCM
   account. The About page opens, with "Menus: none yet", and the number of CUCM's desk and
   cordless phones.
2. Open **Services > Services**, click **Add New**, choose the template "Weather", then **Next**. Type a name, such as
   "Weather in Lyon", and the city, then **Save**. If several places have this name, the page shows them: choose one,
   then **Save** again.
3. Open **Services > Menus** and click **Add New**. Type a name, such as "House". In the first row of the entries,
   choose the service in **Opens**, and an icon if you want one. Click **Save**: the Status box says "Add successful".
4. On the same page, click **Add Phones**, tick a phone near you, then **Add Selected**.
5. Copy the address at the bottom of the page. It looks like
   `http://svc.example.net/psm/phone/menu/1?name=#DEVICENAME#`.
6. Give it to the phone: [Put a menu on a phone](use.md#put-a-menu-on-a-phone).

**System > Settings** has the units of the weather, and turns the weather and the satellite off.

The pages have the same steps in their help: **Help > Contents**, then "PSM Administration Overview", "To begin".

## Check that it works

1. On the phone, press the Services key, then choose the menu. The menu shows its entries.
2. Choose the weather. The phone shows it for your city, its softkeys open the graphs and the satellite picture, and
   **Exit** goes back to the menu.
3. On the server, as root:

   ```bash
   sudo -u voice-psm voice-psm check    # the settings file, the login and the database
   ```

   "Login" says that Voice Apps answers, "Settings file" and "Database" say OK.

If the phone says something else: [Troubleshoot](troubleshoot.md#on-a-phone).

## Upgrade

The same as the installation, with the same link: **Software Upgrades > Install/Upgrade**, or, as root on the server,
`voice-apps-install https://github.com/darkponay/voice-psm`. The page shows the version installed and the one it
found.

- **What stays**: the menus, the services, their pictures, the phones chosen for them, the settings, and
  `/etc/voice-psm/config.toml`. The addresses stay the same.
- **What restarts**: PSM. The phones and the pages have no answer for a few seconds, and nobody is logged out. Apache
  restarts only when PSM's Apache files changed: every application of the server is then unreachable for a few
  seconds.
- **If the new version needs a newer Voice Apps**, the page says so, and nothing is changed:
  [upgrade Voice Apps](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md#upgrade) first.
- **If the new version does not run**, the one before comes back by itself: [Backups and the way
  back](https://github.com/darkponay/voice-apps/blob/main/docs/reference.md#backups-and-the-way-back).

## Uninstall

In CUCM first, delete the IP Phone Services that have an address of PSM: else the phones show an error there.

Then on the server, as root. These commands remove only what is PSM's: first its service, then its Apache files and
its place in the menu, then its files and its user.

```bash
systemctl disable --now voice-psm                # stopped, and no longer started at boot
site=$(voice-apps-update --site)                 # the sites' folders: <site>.d/ and <site>-ssl.d/
rm -f /etc/apache2/$site.d/voice-psm.conf /etc/apache2/$site.d/voice-psm.conf.bak
rm -f /etc/apache2/$site-ssl.d/voice-psm-ssl.conf /etc/apache2/$site-ssl.d/voice-psm-ssl.conf.bak
rm -f /etc/voice-apps.d/voice-psm.toml /etc/voice-apps.d/voice-psm.toml.bak
gpasswd -d www-data voice-psm                    # Apache no longer opens PSM's socket
apache2ctl configtest && systemctl restart apache2
voice-apps-update                                # "Navigation" no longer lists PSM
cp -a /var/lib/voice-psm /root/voice-psm.saved   # only if the menus may be needed again
chown -R root:root /root/voice-psm.saved         # (its user's number may be given to another user)
rm -f /etc/systemd/system/voice-psm.service
rm -rf /etc/systemd/system/voice-psm.service.d   # your changes made with "systemctl edit voice-psm", if any
systemctl daemon-reload
rm -f /usr/local/bin/voice-psm
rm -rf /opt/voice-psm /etc/voice-psm /var/lib/voice-psm
rm -rf /var/backups/voice-apps/voice-psm         # Voice Apps' copy of the previous version and of its database
userdel voice-psm                                # and its group, voice-psm (www-data left it above)
```

- **The menus** go with `/var/lib/voice-psm`. Only root can read the copy in `/root`: it may hold Open-Meteo's key.
- If `database.path`, in `/etc/voice-psm/config.toml`, names another folder, copy or delete that database by hand.
- **What is shared stays**: Voice Apps, its Apache sites, CUCM's images, the other applications and the Debian
  packages.
