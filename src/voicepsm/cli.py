"""The command line:

    voice-psm serve       the service: systemd runs it
    voice-psm check       does what it needs answer? Exit status 1 when the common login does not
    voice-psm settings    every setting, and its value
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sqlite3
import sys
from pathlib import Path

from voiceapps_client import Unavailable, VoiceApps

from voicepsm.config import PATH, Config, ConfigError, load
from voicepsm.server import APP, DEFAULTS, State, create_app
from voicepsm.store import Store, StoreError


def refuse_root(config: Config) -> None:
    """A database that root makes or writes may be closed to the service: these commands are for the service's user."""
    folder = config.database.parent
    if hasattr(os, "geteuid") and os.geteuid() == 0 and folder.exists() and folder.stat().st_uid != 0:
        raise ConfigError(f"run it as the service's user: sudo -u {APP} {APP} ...")


def serve(config: Config) -> int:
    import uvicorn

    from voicepsm.web.views import Views

    state = State(config, Store(config.database), VoiceApps(APP))
    # Apache writes the log of the requests, and it alone reaches the socket.
    uvicorn.Server(uvicorn.Config(create_app(state, Views(state)), uds=config.listen_socket, proxy_headers=False, ws="none",
                                  server_header=False, access_log=False, log_config=None, timeout_keep_alive=75,
                                  timeout_graceful_shutdown=25)).run()
    return 0


def check(config: Config) -> int:
    async def ask() -> tuple[bool, str]:
        apps = VoiceApps(APP)
        try:
            settings = await apps.settings()
            return True, f"Voice Apps answers; CUCM publisher: {settings.publisher or 'not set up yet'}"
        except Unavailable as problem:
            return False, f"{problem} (systemctl status voice-apps)"
        finally:
            await apps.aclose()

    answers, text = asyncio.run(ask())
    print(f"Settings file  {config.path}: OK")
    print(f"Login          {text}")
    print(f"Database       {Store(config.database).path}: OK")
    return 0 if answers else 1


def settings(config: Config) -> int:
    saved = Store(config.database).settings()
    print(f"In {config.path}:")
    print(f"  database.path       {config.database}")
    print(f"  web.listen_socket   {config.listen_socket}")
    print(f"  web.admin_base_url  {config.admin_base_url}")
    print(f"The phones' pages: {config.phone_base_url}/")
    print("On the page System > Settings:")
    for key, default in DEFAULTS.items():
        value = saved.get(key, default)
        shown = ("set" if value else "not set") if key == "weather.key" else value  # a key is never shown
        print(f"  {key:<18}  {shown}{'' if key in saved else ' (the default)'}")
    return 0


COMMANDS = {"serve": serve, "check": check, "settings": settings}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=APP, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=PATH, help=f"the settings file (default: {PATH})")
    parser.add_argument("command", choices=COMMANDS)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.command == "serve" else logging.ERROR,
                        format="%(levelname)s %(name)s: %(message)s")
    for name in ("httpx", "websockets"):  # a line for each question to Voice Apps, for each connection to Home Assistant
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        config = load(args.config)
        refuse_root(config)
        return COMMANDS[args.command](config)
    except (ConfigError, StoreError) as err:
        print(f"error: {err}", file=sys.stderr)
    except sqlite3.Error as err:
        print(f"error: the database: {err}", file=sys.stderr)
    return 2
