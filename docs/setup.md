# Set up PSM

In this order: install it, add a service, publish it to CUCM, then subscribe a phone to it.

The examples use `svc.example.net` for the server. Put your own name in its place.

## Before you begin

- Voice Apps is installed on the server and set up:
  https://github.com/darkponay/voice-apps, version 1.5.0 or later (its
  [Set up](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md)).
- Voice Apps' account in CUCM has three roles: "Standard AXL API Access", "Standard CCM Admin Users" and "Standard
  SERVICEABILITY Read Only". They say where the phones are, and the first one lets PSM read the phone services and
  write its own. "Standard AXL Read Only API Access" is not enough in its place. "SOAP - Real-Time Service APIs" runs
  on the publisher. How to do it: [Voice Apps' CUCM
  setup](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md#cucm-setup), with the roles of PDM. Without
  it, no phone gets its services.
- The server reaches the Internet over HTTPS: GitHub (this repository), `pypi.org` and `files.pythonhosted.org`
  (Python's libraries). For the cities of the weather and of the satellite, also `geocoding-api.open-meteo.com`. For
  the weather, `api.open-meteo.com`, or `customer-api.open-meteo.com` with an API Key of Open-Meteo. For the
  satellite, `view.eumetsat.int`.
- For the rooms of a house: a Home Assistant server that this server reaches, and a user there, without administrator
  rights, for its token. It may wait: [Add a house](use.md#add-a-house).
- The phones reach the server on port 80, and find its name in the DNS.
- The phones keep their own address up to this server. When a router or a proxy puts another one in its place, PSM
  refuses them.
- In CUCM, an account of your own that may subscribe a phone to a service: PSM does not do it.

## Install

1. Open Voice Apps Administration, `https://svc.example.net/voice-apps/`, then **Software Upgrades >
   Install/Upgrade**.
2. Paste this link, then **Next**:

   `https://github.com/darkponay/voice-psm`

3. The page says what it found. Click **Install**, and wait for "Installation Status" to say "Installation successful:
   Phone Services Manager 0.6.0 is installed and running." (with the version you install). You may leave the page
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
   account. The About page opens, with "Services: none yet", and the number of CUCM's desk and
   cordless phones.
2. Open **Services > Services**, click **Add New**, choose the template "Weather", then **Next**. Type a name, such as
   "Weather in Lyon", and the city, then **Save**. If several places have this name, the page shows them: choose one,
   then **Save** again.
3. At the bottom of the same page, click **Publish to CUCM**. PSM shows what it is about to create: click **Publish to
   CUCM** again. The Status box says "Add successful".
4. In Cisco Unified CM Administration, subscribe a phone near you to this service, then apply its configuration:
   [Subscribe the phones](use.md#subscribe-the-phones).

**System > Settings** has the units of the weather, and turns the weather and the satellite off.

The lights of the house on the phones: [Add a house](use.md#add-a-house).

The pages have the same steps in their help: **Help > Contents**, then "PSM Administration Overview", "To begin".

## Check that it works

1. On the phone, press the Services key, then choose the service. A phone that has no other service may open it at once.
2. The phone shows the weather of your city, and its softkeys open the graphs and the satellite picture.
3. On the page of the service, click **Refresh**: the phone is in the list, with "CUCM subscription" in **Allowed By**.
4. On the server, as root:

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
  `/etc/voice-psm/config.toml`. The addresses stay the same. A phone chosen for a service may open it also without a
  subscription in CUCM: **Remove**, on the page of the service, takes it away.
- **What restarts**: PSM. The phones and the pages have no answer for a few seconds, and nobody is logged out. Apache
  restarts only when PSM's Apache files changed: every application of the server is then unreachable for a few
  seconds.
- **If the new version needs a newer Voice Apps**, the page says so, and nothing is changed:
  [upgrade Voice Apps](https://github.com/darkponay/voice-apps/blob/main/docs/setup.md#upgrade) first.
- **If the new version does not run**, the one before comes back by itself: [Backups and the way
  back](https://github.com/darkponay/voice-apps/blob/main/docs/reference.md#backups-and-the-way-back).

## Uninstall

On PSM's pages first, click **Delete from CUCM** on the page of each service that is in CUCM: CUCM restarts at once the
phones that are subscribed to it. Then, in CUCM, delete the other phone services that have an address of PSM, with
`/psm/phone/` in it: those of the menus, and those of services that were deleted in PSM. Else the phones show an error
there.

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
cp -a /var/lib/voice-psm /root/voice-psm.saved   # only if the services may be needed again
chown -R root:root /root/voice-psm.saved         # (its user's number may be given to another user)
rm -f /etc/systemd/system/voice-psm.service
rm -rf /etc/systemd/system/voice-psm.service.d   # your changes made with "systemctl edit voice-psm", if any
systemctl daemon-reload
rm -f /usr/local/bin/voice-psm
rm -rf /opt/voice-psm /etc/voice-psm /var/lib/voice-psm
rm -rf /var/backups/voice-apps/voice-psm         # Voice Apps' copy of the previous version and of its database
userdel voice-psm                                # and its group, voice-psm (www-data left it above)
```

- **The services and the menus** go with `/var/lib/voice-psm`. Only root can read the copy in `/root`: it holds the
  password of Voice Apps' account in CUCM, the passwords and the tokens of the connected systems, such as Home
  Assistant, and Open-Meteo's key if there is one.
- **In Home Assistant**, delete the token if no other application of the server uses it.
- If `database.path`, in `/etc/voice-psm/config.toml`, names another folder, copy or delete that database by hand.
- **What is shared stays**: Voice Apps, its Apache sites, CUCM's images, the other applications and the Debian
  packages.
