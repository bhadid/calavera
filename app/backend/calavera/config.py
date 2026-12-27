"""Process configuration, read once from the environment.

These are deployment facts (paths, service addresses) that cannot change while
the app runs. Everything a user may change at runtime lives in `settings.py`.
The music library's own (its folder, the media server) are read by
calavera_library/config.py.
"""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path

# Always accepted as Host: requests from this machine or container (the
# health check uses 127.0.0.1). A DNS-rebinding page cannot send these, as
# its requests carry its own domain.
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def host_name(value: str) -> str:
    """The bare host name in a Host header or an ALLOWED_HOSTS entry: lower
    case, without scheme, path, port and IPv6 brackets. Both sides of the Host
    check go through this, so `calavera.lan:8443` or `http://calavera.lan/`
    in ALLOWED_HOSTS match requests for calavera.lan."""
    value = value.strip().lower()
    if "://" in value:
        value = value.split("://", 1)[1]
    value = value.split("/", 1)[0]
    if value.startswith("["):
        return value[1:].split("]", 1)[0]
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def is_ip(host: str) -> bool:
    """Whether a bare host name (see host_name) is an IP address. Requests by
    IP address are always accepted: a DNS-rebinding page's requests carry its
    own domain name, never an address."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


class ConfigError(Exception):
    """A setting that Calavera must not start with."""


def proxies(value: str) -> tuple[str, ...]:
    """The addresses and networks in TRUSTED_PROXIES. A mistake stops the
    start: quietly trusting nobody, or everybody, would go unnoticed."""
    found = []
    for entry in filter(None, map(str.strip, value.split(","))):
        try:
            network = ipaddress.ip_network(entry)
        except ValueError as e:
            raise ConfigError(f"TRUSTED_PROXIES: {entry!r} is not an IP address or network, such as 192.168.1.5 or 172.20.0.0/16 ({e}).") from e
        if network.prefixlen == 0:
            raise ConfigError(f"TRUSTED_PROXIES: {entry} is every address there is. Name only your reverse proxy.")
        found.append(str(network))
    return tuple(found)


@dataclass(frozen=True)
class Config:
    # The database. None: in memory only, gone after a restart
    # (CALAVERA_IN_MEMORY=1, see compose.in-memory.yaml).
    data_dir: Path | None
    staging_dir: Path       # downloads in progress, one folder per job
    static_dir: Path        # built frontend
    wrapper_url: str        # wrapper-lite API
    supervisor_url: str     # wrapper supervisor control API
    control_token_file: Path
    amdl_bin: str
    ffmpeg_bin: str
    # Host names the UI may be reached by, besides LOCAL_HOSTS. Requests with
    # any other Host header are refused (DNS rebinding).
    allowed_hosts: tuple[str, ...] = ()
    api_docs: bool = False      # serve /api/docs, which loads assets from a CDN
    # Calavera's own login (auth.py). Off: a login proxy in front does it.
    login: bool = True
    password: str = ""          # from the environment; empty: chosen in the UI
    # The second password, for restricted access. Empty: set in the UI, or none.
    restricted_password: str = ""
    # Reverse proxies whose X-Forwarded-For is believed (proxy.py).
    trusted_proxies: tuple[str, ...] = ()

    @property
    def db_path(self) -> Path | None:
        return self.data_dir / "calavera.db" if self.data_dir else None


def load() -> Config:
    env = os.environ.get
    return Config(
        data_dir=None if env("CALAVERA_IN_MEMORY", "") == "1" else Path(env("CALAVERA_DATA_DIR", "/data")),
        staging_dir=Path(env("CALAVERA_STAGING_DIR", "/staging")),
        static_dir=Path(env("CALAVERA_STATIC_DIR", "/app/static")),
        wrapper_url=env("CALAVERA_WRAPPER_URL", "http://wrapper:12340").rstrip("/"),
        supervisor_url=env("CALAVERA_SUPERVISOR_URL", "http://wrapper:12341").rstrip("/"),
        control_token_file=Path(env("CALAVERA_CONTROL_TOKEN_FILE", "/control/token")),
        amdl_bin=env("CALAVERA_AMDL_BIN", "amdl"),
        ffmpeg_bin=env("CALAVERA_FFMPEG_BIN", "ffmpeg"),
        allowed_hosts=tuple(h for h in map(host_name, env("CALAVERA_ALLOWED_HOSTS", "").split(",")) if h),
        api_docs=env("CALAVERA_API_DOCS", "") == "1",
        login=env("CALAVERA_LOGIN", "on").strip().lower() not in ("off", "0", "false", "no"),
        password=env("CALAVERA_PASSWORD", ""),
        restricted_password=env("CALAVERA_RESTRICTED_PASSWORD", ""),
        trusted_proxies=proxies(env("CALAVERA_TRUSTED_PROXIES", "")),
    )
