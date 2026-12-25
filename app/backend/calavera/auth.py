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
used from a copy of the database. Each session has an id of its own, which
says nothing about the token, and a name ("Safari on iPhone"): the Account
page lists and ends sessions by them, and jobs keep both. Changing the
password ends every other session; `python -m calavera reset-password` ends
them all.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sys
import threading
import time
from collections import deque

from .db import Database
from .settings import tidy_line

PASSWORD_KEY = "auth.password"   # {"salt", "hash", "changed_at"}
OLD_SESSIONS_KEY = "auth.sessions"  # until 0.19.0; now the sessions table
COOKIE = "calavera_session"
SESSION_SECONDS = 30 * 86400     # since last use
SEEN_EVERY = 300                 # how often a session's last use is written
SESSION_NAME_MAX = 40
MAX_SESSIONS = 50
MIN_PASSWORD = 8
# Wrong passwords or setup codes per client in FAILURE_WINDOW seconds before
# it has to wait (429). A client is an address: behind a reverse proxy, all
# browsers together. The setup code has 40 bits; at this rate guessing it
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


# What a User-Agent says, the first match wins: most browsers also name others.
_BROWSERS = (
    ("Edg", "Edge"), ("OPR/", "Opera"), ("FxiOS", "Firefox"), ("Firefox/", "Firefox"), ("SamsungBrowser", "Samsung Internet"),
    ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"), ("curl/", "curl"),
)
_SYSTEMS = (
    ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("CrOS", "ChromeOS"), ("Windows", "Windows"),
    ("Macintosh", "Mac"), ("Linux", "Linux"),
)


def device_name(user_agent: str) -> str:
    """A session's first name, e.g. "Safari on iPhone". Only a hint: browsers
    say what they like here (Brave says Chrome, an iPad often says Mac)."""
    browser = next((name for sign, name in _BROWSERS if sign in user_agent), "")
    system = next((name for sign, name in _SYSTEMS if sign in user_agent), "")
    return " on ".join(filter(None, (browser, system))) or "Unknown browser"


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
        self._failures_lock = threading.Lock()
        # Held to change the password, and to start a session with it: one
        # that was checked before a change must not get a session after it.
        self._password_lock = threading.Lock()
        db.delete_kv(OLD_SESSIONS_KEY)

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
    def _attempt(self, client: str) -> float:
        """Count an attempt, or refuse it (429) after too many failed ones.
        It counts before the password is checked, so attempts made at the
        same time cannot slip past; `_succeeded` takes a right one back."""
        now = time.monotonic()
        with self._failures_lock:
            for known in list(self._failures):
                recent = self._failures[known]
                while recent and now - recent[0] > FAILURE_WINDOW:
                    recent.popleft()
                if not recent:
                    del self._failures[known]
            recent = self._failures.setdefault(client, deque())
            if len(recent) >= MAX_FAILURES:
                wait = int(FAILURE_WINDOW - (now - recent[0])) + 1
                raise AuthError(f"Too many attempts. Try again in {wait // 60 + 1} minutes.", 429)
            recent.append(now)
        return now

    def _succeeded(self, client: str, attempt: float) -> None:
        """Only this attempt no longer counts: the failed ones before it do."""
        with self._failures_lock:
            recent = self._failures.get(client)
            if recent and attempt in recent:
                recent.remove(attempt)

    # -- password ------------------------------------------------------------
    def _password_matches(self, password: str, stored: dict | None) -> bool:
        if self._env_password:
            return hmac.compare_digest(password.encode(), self._env_password.encode())
        if not stored:
            return False
        return hmac.compare_digest(hash_password(password, bytes.fromhex(stored["salt"])).hex(), stored["hash"])

    def _new_password(self, password: str) -> dict:
        if len(password) < MIN_PASSWORD:
            raise AuthError(f"Choose a password of at least {MIN_PASSWORD} characters.", 422)
        salt = secrets.token_bytes(16)
        return {"salt": salt.hex(), "hash": hash_password(password, salt).hex(), "changed_at": time.time()}

    def check_setup_code(self, code: str, client: str) -> None:
        """Refuse a wrong setup code (counted as a failed attempt). The UI
        asks before the password step, so a typo shows at once."""
        if not self.needs_setup():
            raise AuthError("A password is already set.", 409)
        attempt = self._attempt(client)
        self.announce_setup()
        given = code.strip().upper().replace(" ", "")
        if len(given) == 8:
            given = f"{given[:4]}-{given[4:]}"
        if not self.setup_code or not hmac.compare_digest(given.encode(), self.setup_code.encode()):
            raise AuthError("That is not the setup code. It is in the log: docker compose logs app", 401)
        self._succeeded(client, attempt)

    def setup(self, code: str, password: str, client: str, name: str = "") -> str:
        """Choose the first password; returns a new session token."""
        self.check_setup_code(code, client)
        chosen = self._new_password(password)
        with self._password_lock:
            if not self.needs_setup():
                raise AuthError("A password is already set.", 409)
            self._db.set_kv(PASSWORD_KEY, chosen)
            self.setup_code = None
            token = self.new_session(name)
        log("A password was set in the UI.")
        return token

    def login(self, password: str, client: str, name: str = "") -> str:
        """Returns a new session token. `name`: what to call the session."""
        if not self.configured():
            raise AuthError("No password is set yet.", 409)
        attempt = self._attempt(client)
        stored = self._db.get_kv(PASSWORD_KEY)
        if self._password_matches(password, stored):
            with self._password_lock:
                if self.from_env or self._db.get_kv(PASSWORD_KEY) == stored:
                    self._succeeded(client, attempt)
                    return self.new_session(name)
        raise AuthError("Wrong password.", 401)

    def change_password(self, current: str, new: str, token: str | None, client: str) -> None:
        if self.from_env:
            raise AuthError("The password is set in .env (APP_PASSWORD); change it there.", 409)
        attempt = self._attempt(client)
        stored = self._db.get_kv(PASSWORD_KEY)
        if not self._password_matches(current, stored):
            raise AuthError("The current password is wrong.", 401)
        self._succeeded(client, attempt)
        chosen = self._new_password(new)
        with self._password_lock:
            if self._db.get_kv(PASSWORD_KEY) != stored:
                raise AuthError("The password was changed meanwhile. Try again.", 409)
            self._db.set_kv(PASSWORD_KEY, chosen)
            self.end_other_sessions(token)  # every other browser has to sign in again

    # -- sessions ------------------------------------------------------------
    def new_session(self, name: str = "") -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        self._db.insert_session({
            "id": secrets.token_hex(8), "token_hash": token_key(token), "access": "full",
            "name": name or "Unknown browser", "created_at": now, "seen_at": now,
        })
        self._db.prune_sessions(now - SESSION_SECONDS, MAX_SESSIONS)
        return token

    def session(self, token: str | None) -> dict | None:
        """The session a token belongs to, or None. Notes that it was used."""
        session = self._db.get_session(token_key(token)) if token else None
        now = time.time()
        if not session or now - session["seen_at"] >= SESSION_SECONDS:
            return None
        if now - session["seen_at"] >= SEEN_EVERY:
            self._db.touch_session(session["id"], now)
        return session

    def session_valid(self, token: str | None) -> bool:
        return self.session(token) is not None

    def sessions(self, token: str | None) -> list[dict]:
        """Every session, this browser's (`current`) first, without the
        hashes of their tokens."""
        mine = token_key(token) if token else ""
        now = time.time()
        found = [
            {"id": s["id"], "name": s["name"], "created_at": s["created_at"], "seen_at": s["seen_at"], "current": s["token_hash"] == mine}
            for s in self._db.list_sessions() if now - s["seen_at"] < SESSION_SECONDS
        ]
        return sorted(found, key=lambda s: not s["current"])

    def rename_session(self, session_id: str, name: str) -> str:
        """Returns the name as it was kept."""
        name = tidy_line(name)[:SESSION_NAME_MAX].strip()
        if not name:
            raise AuthError("Enter a name.", 422)
        if not self._db.rename_session(session_id, name):
            raise AuthError("That browser is no longer signed in.", 404)
        return name

    def end_session_by_id(self, session_id: str) -> None:
        if not self._db.delete_session(session_id):
            raise AuthError("That browser is no longer signed in.", 404)

    def end_other_sessions(self, token: str | None) -> int:
        """End every session but the one of `token`; returns how many."""
        mine = self._db.get_session(token_key(token)) if token else None
        return self._db.delete_sessions(keep=mine["id"] if mine else "")

    def end_session(self, token: str | None) -> None:
        mine = self._db.get_session(token_key(token)) if token else None
        if mine:
            self._db.delete_session(mine["id"])


def reset(db: Database) -> None:
    """Forget the password and end every session (the reset-password command)."""
    db.delete_kv(PASSWORD_KEY)
    db.delete_sessions()
