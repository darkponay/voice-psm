"""The settings file, /etc/voice-psm/config.toml: what the service needs before its database and its pages exist."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

PATH = Path("/etc/voice-psm/config.toml")
KEYS = {"database.path", "web.listen_socket", "web.admin_base_url"}


class ConfigError(Exception):
    """A settings file that cannot be used: the text says why."""


@dataclass(frozen=True)
class Config:
    path: Path  # of the settings file itself
    database: Path
    listen_socket: str  # the Unix socket that Apache connects to
    admin_base_url: str  # the pages' address, as the browser shows it, without a last "/"

    @property
    def phone_base_url(self) -> str:
        """The address of the phones' pages: the same server and the same place, on port 80. The phones ask no more: HTTPS
        wants a certificate that each of them trusts."""
        place = urlsplit(self.admin_base_url)
        return f"http://{place.hostname}{place.path}/phone"


def load(path: Path = PATH) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as err:
        raise ConfigError(f"cannot read {path}: {err.strerror}") from None
    except ValueError as err:  # not TOML, or not UTF-8
        raise ConfigError(f"{path}: {err}") from None
    found = {}
    for section, values in data.items():
        if isinstance(values, dict):
            found |= {f"{section}.{key}": value for key, value in values.items()}
        else:  # a line before the first [section]
            found[section] = values
    # Every key must be there, and no other: a typing mistake is said, never ignored.
    wrong = [f"{key} is {'missing' if key in KEYS else 'unknown'}" for key in sorted(KEYS ^ set(found))]
    wrong += [f"{key} must be a text in quotes" for key in sorted(KEYS & set(found)) if not isinstance(found[key], str)]
    if wrong:
        raise ConfigError(f"{path}: {', '.join(wrong)}")
    socket, url = found["web.listen_socket"], found["web.admin_base_url"].rstrip("/")
    if not socket.startswith("/"):
        raise ConfigError(f"{path}: web.listen_socket must be the path of a file, starting with /")
    if not re.fullmatch(r"https://[^/\s]+/\S+", url):
        raise ConfigError(f"{path}: web.admin_base_url must be an https address, as https://svc.example.net/psm")
    return Config(path, Path(found["database.path"]), socket, url)
