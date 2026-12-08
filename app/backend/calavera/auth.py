"""Calavera's own login: one password for the household.

The password is chosen in the UI on first start. To prove that whoever
chooses it has access to the server, that needs a one-time setup code,
which the app prints to its log (`docker compose logs app`). Or it comes
from the environment (CALAVERA_PASSWORD), for automated installs and the
in-memory mode, where a chosen one would be lost at every restart. With
CALAVERA_LOGIN=off there is no login, for an install behind a login proxy
of its own.

A signed-in browser holds a random session token in a cookie; the database
keeps only its SHA-256 (with the password's scrypt hash), so neither can be
used from a copy of the database. Changing the password ends every other
session; `python -m calavera reset-password` ends them all.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sys
import time
from collections import deque

from .db import Database

PASSWORD_KEY = "auth.password"   # {"salt", "hash", "changed_at"}
SESSIONS_KEY = "auth.sessions"   # {sha256 of the token: {"created", "seen"}}
COOKIE = "calavera_session"
SESSION_SECONDS = 30 * 86400     # since last use
SEEN_EVERY = 3600                # how often a session's last use is written
MAX_SESSIONS = 50
MIN_PASSWORD = 8
# Wrong passwords or setup codes per client in FAILURE_WINDOW seconds before
# it has to wait (429). The setup code has 40 bits; at this rate guessing it
# takes far longer than anyone waits to set a password.
MAX_FAILURES = 5
FAILURE_WINDOW = 300
# The setup code: no 0/O, 1/I/L, so it can be read off a log and typed.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)


def token_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def log(message: str) -> None:
    print(f"calavera: {message}", file=sys.stderr, flush=True)


class AuthError(Exception):
    """A refusal whose message can be shown; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class Auth:
    def __init__(self, db: Database, enabled: bool = True, env_password: str = "") -> None:
        self._db = db
        self.enabled = enabled
        self._env_password = env_password
        self.setup_code: str | None = None
        self._failures: dict[str, deque[float]] = {}

    # -- state ---------------------------------------------------------------
    @property
    def from_env(self) -> bool:
        return bool(self._env_password)

    def configured(self) -> bool:
        return self.from_env or self._db.get_kv(PASSWORD_KEY) is not None

    def needs_setup(self) -> bool:
        return self.enabled and not self.configured()

    def announce_setup(self) -> None:
        """Make a setup code and log it, if a password is still to be chosen
        and none was made yet (at start, and after a reset from the command line)."""
        if not self.needs_setup():
            self.setup_code = None
            return
        if self.setup_code is None:
            raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
            self.setup_code = f"{raw[:4]}-{raw[4:]}"
            log(f"No password is set yet. Open Calavera and choose one with the setup code {self.setup_code}")

    def state(self, token: str | None) -> dict:
        self.announce_setup()
        return {
            "enabled": self.enabled,
            "configured": self.configured(),
            "from_env": self.from_env,
            "signed_in": not self.enabled or self.session_valid(token),
        }

    # -- failures ------------------------------------------------------------
    def _check_rate(self, client: str) -> None:
        now = time.monotonic()
        recent = self._failures.setdefault(client, deque())
        while recent and now - recent[0] > FAILURE_WINDOW:
            recent.popleft()
        if len(recent) >= MAX_FAILURES:
            wait = int(FAILURE_WINDOW - (now - recent[0])) + 1
            raise AuthError(f"Too many attempts. Try again in {wait // 60 + 1} minutes.", 429)

    def _failed(self, client: str, message: str) -> AuthError:
        self._failures.setdefault(client, deque()).append(time.monotonic())
        return AuthError(message, 401)

    # -- password ------------------------------------------------------------
    def _password_matches(self, password: str) -> bool:
        if self._env_password:
            return hmac.compare_digest(password.encode(), self._env_password.encode())
        stored = self._db.get_kv(PASSWORD_KEY)
        if not stored:
            return False
        return hmac.compare_digest(hash_password(password, bytes.fromhex(stored["salt"])).hex(), stored["hash"])

    def _store_password(self, password: str) -> None:
        if len(password) < MIN_PASSWORD:
            raise AuthError(f"Choose a password of at least {MIN_PASSWORD} characters.", 422)
        salt = secrets.token_bytes(16)
        self._db.set_kv(PASSWORD_KEY, {"salt": salt.hex(), "hash": hash_password(password, salt).hex(), "changed_at": time.time()})

    def check_setup_code(self, code: str, client: str) -> None:
        """Refuse a wrong setup code (counted as a failed attempt). The UI
        asks before the password step, so a typo shows at once."""
        if not self.needs_setup():
            raise AuthError("A password is already set.", 409)
        self._check_rate(client)
        self.announce_setup()
        given = code.strip().upper().replace(" ", "")
        if len(given) == 8:
            given = f"{given[:4]}-{given[4:]}"
        if not self.setup_code or not hmac.compare_digest(given, self.setup_code):
            raise self._failed(client, "That is not the setup code. It is in the log: docker compose logs app")

    def setup(self, code: str, password: str, client: str) -> str:
        """Choose the first password; returns a new session token."""
        self.check_setup_code(code, client)
        self._store_password(password)
        self.setup_code = None
        log("A password was set in the UI.")
        return self.new_session()

    def login(self, password: str, client: str) -> str:
        if not self.configured():
            raise AuthError("No password is set yet.", 409)
        self._check_rate(client)
        if not self._password_matches(password):
            raise self._failed(client, "Wrong password.")
        self._failures.pop(client, None)
        return self.new_session()

    def change_password(self, current: str, new: str, token: str | None, client: str) -> None:
        if self.from_env:
            raise AuthError("The password is set in .env (APP_PASSWORD); change it there.", 409)
        self._check_rate(client)
        if not self._password_matches(current):
            raise self._failed(client, "The current password is wrong.")
        self._store_password(new)
        # Every other browser has to sign in again.
        keep = token_key(token) if token else None
        sessions = self._db.get_kv(SESSIONS_KEY) or {}
        self._db.set_kv(SESSIONS_KEY, {k: v for k, v in sessions.items() if k == keep})

    # -- sessions ------------------------------------------------------------
    def new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        sessions = {
            k: v for k, v in (self._db.get_kv(SESSIONS_KEY) or {}).items() if now - v["seen"] < SESSION_SECONDS
        }
        sessions[token_key(token)] = {"created": now, "seen": now}
        newest = sorted(sessions.items(), key=lambda kv: kv[1]["seen"], reverse=True)[:MAX_SESSIONS]
        self._db.set_kv(SESSIONS_KEY, dict(newest))
        return token

    def session_valid(self, token: str | None) -> bool:
        if not token:
            return False
        sessions = self._db.get_kv(SESSIONS_KEY) or {}
        session = sessions.get(token_key(token))
        now = time.time()
        if not session or now - session["seen"] >= SESSION_SECONDS:
            return False
        if now - session["seen"] >= SEEN_EVERY:
            session["seen"] = now
            self._db.set_kv(SESSIONS_KEY, sessions)
        return True

    def end_session(self, token: str | None) -> None:
        if not token:
            return
        sessions = self._db.get_kv(SESSIONS_KEY) or {}
        if sessions.pop(token_key(token), None) is not None:
            self._db.set_kv(SESSIONS_KEY, sessions)


def reset(db: Database) -> None:
    """Forget the password and end every session (the reset-password command)."""
    db.delete_kv(PASSWORD_KEY)
    db.delete_kv(SESSIONS_KEY)
