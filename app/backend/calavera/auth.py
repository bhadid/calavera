"""Calavera's own login: one password for the household, and if wanted a
second one for restricted access.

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
password ends every other session with full access; `python -m calavera
reset-password` ends them all.

The second password (off until it is set, in the UI or as
CALAVERA_RESTRICTED_PASSWORD) starts sessions that may search and download
to their device, nothing else (see access.py). There is one field to sign
in: which password it was decides. Setting, changing or removing it ends
every restricted session.

Where a reverse proxy allows restricted access only (access.restricted_only),
`restricted_only` is passed in here: the main password is then not even
compared, so the answer to it is that to any wrong one, and full sessions
do not count.

A browser with restricted access is asked once whose it is (`person`), as
everyone there shares a password and many have the same phone. That is a
label for whoever has full access, not proof of anything.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sys
import threading
import time
from collections import deque

from .access import FULL, RESTRICTED
from .db import Database
from .settings import tidy_line

PASSWORD_KEY = "auth.password"   # {"salt", "hash", "changed_at"}
RESTRICTED_KEY = "auth.restricted"  # the same, for restricted access
# The hash of the last CALAVERA_RESTRICTED_PASSWORD, to notice a new one.
RESTRICTED_ENV_KEY = "auth.restricted_env"
OLD_SESSIONS_KEY = "auth.sessions"  # until 0.19.0; now the sessions table
COOKIE = "calavera_session"
SESSION_SECONDS = 30 * 86400     # since last use
SEEN_EVERY = 300                 # how often a session's last use is written
SESSION_NAME_MAX = 40
MAX_SESSIONS = 50
MIN_PASSWORD = 8
# Wrong passwords or setup codes per client in FAILURE_WINDOW seconds before
# it has to wait (429). A client is an address (proxy.client_key): behind a
# reverse proxy that is not in TRUSTED_PROXIES, all browsers together. The
# setup code has 40 bits; at this rate guessing it takes far longer than
# anyone waits to set a password. Where only restricted access is allowed,
# attempts count apart, so that nobody there can lock anyone out of the main
# sign-in; and all clients there together have a limit too.
MAX_FAILURES = 5
MAX_FAILURES_RESTRICTED_ONLY = 30
FAILURE_WINDOW = 300
# The setup code: no 0/O, 1/I/L, so it can be read off a log and typed.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}


# Each hash takes 32 MB of memory while it is made. Two at once, or many
# sign-ins at the same moment could use up what the container may have.
_HASHING = threading.BoundedSemaphore(2)


def hash_password(password: str, salt: bytes) -> bytes:
    with _HASHING:
        return hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)


def token_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def restricted_token_key(token: str) -> str:
    """Restricted sessions are kept under another hash of their token than
    full ones: Calavera 0.19 has the same table but knows full access only,
    and after going back to it their tokens must fit nothing."""
    return hashlib.sha256(b"restricted:" + token.encode()).hexdigest()


def token_keys(token: str) -> tuple[str, str]:
    return token_key(token), restricted_token_key(token)


def matches(password: str, stored: dict | None) -> bool:
    """Whether `password` is the one `stored` ({"salt", "hash"}) was made from."""
    if not stored:
        return False
    return hmac.compare_digest(hash_password(password, bytes.fromhex(stored["salt"])).hex(), stored["hash"])


def make_record(password: str) -> dict:
    salt = secrets.token_bytes(16)
    return {"salt": salt.hex(), "hash": hash_password(password, salt).hex(), "changed_at": time.time()}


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


def _tidy_name(name: str) -> str:
    return tidy_line(name)[:SESSION_NAME_MAX].strip()


def label(session: dict) -> str:
    """What a session is called in lists and on its jobs: "Anna · Safari on iPhone"."""
    return " · ".join(filter(None, (session.get("person"), session["name"])))


def log(message: str) -> None:
    print(f"calavera: {message}", file=sys.stderr, flush=True)


class AuthError(Exception):
    """A refusal whose message can be shown; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class Auth:
    def __init__(self, db: Database, enabled: bool = True, env_password: str = "", env_restricted: str = "") -> None:
        self._db = db
        self.enabled = enabled
        self._env_password = env_password
        self._env_restricted = env_restricted
        self.setup_code: str | None = None
        # By whether only restricted access is allowed there, and client.
        self._failures: dict[tuple[bool, str], deque[float]] = {}
        self._failures_lock = threading.Lock()
        # Held to change the password, and to start a session with it: one
        # that was checked before a change must not get a session after it.
        self._password_lock = threading.Lock()
        db.delete_kv(OLD_SESSIONS_KEY)

    def start(self) -> None:
        """When the app starts: notice what changed in the environment."""
        if self._env_restricted:
            if not matches(self._env_restricted, self._db.get_kv(RESTRICTED_ENV_KEY)):
                self._db.delete_sessions(access=RESTRICTED)
                self._db.set_kv(RESTRICTED_ENV_KEY, make_record(self._env_restricted))
            if self.enabled and self.configured() and self._password_matches(self._env_restricted, self._db.get_kv(PASSWORD_KEY)):
                log("RESTRICTED_PASSWORD is the same as the main password, so it gives full access. Choose another one.")
        else:
            self._db.delete_kv(RESTRICTED_ENV_KEY)
            if not self.restricted_on():
                self._db.delete_sessions(access=RESTRICTED)
        self.announce_setup()

    # -- state ---------------------------------------------------------------
    @property
    def from_env(self) -> bool:
        return bool(self._env_password)

    def configured(self) -> bool:
        return self.from_env or self._db.get_kv(PASSWORD_KEY) is not None

    def restricted_on(self) -> bool:
        """Whether there is a password for restricted access."""
        return self.enabled and (bool(self._env_restricted) or self._db.get_kv(RESTRICTED_KEY) is not None)

    def restricted_state(self) -> dict:
        return {"on": self.restricted_on(), "from_env": bool(self._env_restricted), "available": self.enabled}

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

    def state(self, token: str | None, restricted_only: bool = False) -> dict:
        if restricted_only:
            # Always the same but for the session: nothing about the main
            # password, or whether there is one.
            session = self.session(token, True) if self.enabled else None
            return {
                "enabled": True, "configured": True, "from_env": False,
                "signed_in": session is not None, "access": session["access"] if session else None,
                "ask_name": self._ask_name(session), "restricted_only": True,
            }
        self.announce_setup()
        session = self.session(token) if self.enabled else None
        return {
            "enabled": self.enabled,
            "configured": self.configured(),
            "from_env": self.from_env,
            "signed_in": not self.enabled or session is not None,
            # Of this browser; null when it is not signed in.
            "access": FULL if not self.enabled else session["access"] if session else None,
            "ask_name": self._ask_name(session),
            "restricted_only": False,
        }

    @staticmethod
    def _ask_name(session: dict | None) -> bool:
        """Whether to ask whose browser this is."""
        return session is not None and session["access"] == RESTRICTED and not session["person"]

    # -- failures ------------------------------------------------------------
    def _attempt(self, client: str, restricted_only: bool = False) -> float:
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
            key = (restricted_only, client)
            mine = self._failures.get(key, ())
            everyone = sorted(at for k, times in self._failures.items() if k[0] for at in times) if restricted_only else []
            for times, limit in ((mine, MAX_FAILURES), (everyone, MAX_FAILURES_RESTRICTED_ONLY)):
                if len(times) >= limit:
                    wait = int(FAILURE_WINDOW - (now - times[-limit])) + 1
                    raise AuthError(f"Too many attempts. Try again in {wait // 60 + 1} minutes.", 429)
            self._failures.setdefault(key, deque()).append(now)
        return now

    def _succeeded(self, client: str, attempt: float, restricted_only: bool = False) -> None:
        """Only this attempt no longer counts: the failed ones before it do."""
        with self._failures_lock:
            recent = self._failures.get((restricted_only, client))
            if recent and attempt in recent:
                recent.remove(attempt)

    # -- password ------------------------------------------------------------
    def _password_matches(self, password: str, stored: dict | None) -> bool:
        if self._env_password:
            return hmac.compare_digest(password.encode(), self._env_password.encode())
        return matches(password, stored)

    def _restricted_matches(self, password: str, stored: dict | None) -> bool:
        if self._env_restricted:
            return hmac.compare_digest(password.encode(), self._env_restricted.encode())
        return matches(password, stored)

    def _new_password(self, password: str) -> dict:
        if len(password) < MIN_PASSWORD:
            raise AuthError(f"Choose a password of at least {MIN_PASSWORD} characters.", 422)
        return make_record(password)

    def _refuse_same(self, same: bool) -> None:
        if same:
            raise AuthError("The passwords for full and for restricted access must differ.", 422)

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
            self._refuse_same(self._restricted_matches(password, self._db.get_kv(RESTRICTED_KEY)))
            if not self.needs_setup():
                raise AuthError("A password is already set.", 409)
            self._db.set_kv(PASSWORD_KEY, chosen)
            self.setup_code = None
            token = self.new_session(name)
        log("A password was set in the UI.")
        return token

    def login(self, password: str, client: str, name: str = "", restricted_only: bool = False) -> str:
        """Returns a new session token, with the access that the password
        gives. `name`: what to call the session."""
        if not restricted_only and not self.configured():
            raise AuthError("No password is set yet.", 409)
        attempt = self._attempt(client, restricted_only)
        # The main password first: were the two the same, it decides.
        main = (PASSWORD_KEY, FULL, self._password_matches)
        second = (RESTRICTED_KEY, RESTRICTED, self._restricted_matches)
        for key, access, right in (second,) if restricted_only else (main, second):
            stored = self._db.get_kv(key)
            if right(password, stored):
                if restricted_only and not self._only_restricted(password):
                    break
                with self._password_lock:
                    if self._db.get_kv(key) == stored:
                        self._succeeded(client, attempt, restricted_only)
                        return self.new_session(name, access)
                break
        raise AuthError("Wrong password.", 401)

    def _only_restricted(self, password: str) -> bool:
        """Whether the right password for restricted access may be used where
        nothing else is allowed: not with the login off, before there is a
        main password, or if it is the main password too."""
        return self.enabled and self.configured() and not self._password_matches(password, self._db.get_kv(PASSWORD_KEY))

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
            self._refuse_same(self._restricted_matches(new, self._db.get_kv(RESTRICTED_KEY)))
            if self._db.get_kv(PASSWORD_KEY) != stored:
                raise AuthError("The password was changed meanwhile. Try again.", 409)
            self._db.set_kv(PASSWORD_KEY, chosen)
            # Every other browser that had it has to sign in again.
            self._db.delete_sessions(keep=self._id_of(token), access=FULL)

    def set_restricted_password(self, password: str) -> None:
        """Set or change the password for restricted access; whoever used the
        old one is signed out."""
        self._restricted_from_ui()
        chosen = self._new_password(password)
        with self._password_lock:
            self._refuse_same(self._password_matches(password, self._db.get_kv(PASSWORD_KEY)))
            self._db.set_kv(RESTRICTED_KEY, chosen)
            self._db.delete_sessions(access=RESTRICTED)

    def remove_restricted_password(self) -> None:
        """Restricted access is off again, and its sessions end."""
        self._restricted_from_ui()
        with self._password_lock:
            self._db.delete_kv(RESTRICTED_KEY)
            self._db.delete_sessions(access=RESTRICTED)

    def _restricted_from_ui(self) -> None:
        if not self.enabled:
            raise AuthError("Restricted access needs Calavera's own login, which is off (LOGIN=off).", 409)
        if self._env_restricted:
            raise AuthError("The password for restricted access is set in .env (RESTRICTED_PASSWORD); change it there.", 409)

    # -- sessions ------------------------------------------------------------
    def new_session(self, name: str = "", access: str = FULL) -> str:
        token = secrets.token_urlsafe(32)
        key = token_key(token) if access == FULL else restricted_token_key(token)
        now = time.time()
        self._db.insert_session({
            "id": secrets.token_hex(8), "token_hash": key, "access": access,
            "name": name or "Unknown browser", "created_at": now, "seen_at": now,
        })
        self._db.prune_sessions(now - SESSION_SECONDS, MAX_SESSIONS)
        return token

    def session(self, token: str | None, restricted_only: bool = False) -> dict | None:
        """The session a token belongs to, or None. Notes that it was used."""
        session = self._db.get_session(*token_keys(token)) if token else None
        now = time.time()
        if not session or now - session["seen_at"] >= SESSION_SECONDS:
            return None
        if session["access"] != FULL and not self.restricted_on():
            return None
        if restricted_only and session["access"] != RESTRICTED:
            return None
        if now - session["seen_at"] >= SEEN_EVERY:
            self._db.touch_session(session["id"], now)
        return session

    def session_valid(self, token: str | None) -> bool:
        return self.session(token) is not None

    def sessions(self, token: str | None) -> list[dict]:
        """Every session, this browser's (`current`) first, without the
        hashes of their tokens."""
        mine = self._id_of(token)
        now = time.time()
        found = [
            {**{k: s[k] for k in ("id", "name", "person", "access", "created_at", "seen_at")}, "current": s["id"] == mine}
            for s in self._db.list_sessions() if now - s["seen_at"] < SESSION_SECONDS
        ]
        return sorted(found, key=lambda s: not s["current"])

    def rename_session(self, session_id: str, name: str, person: str | None = None) -> dict:
        """Returns the session as it is now. `person`: whose browser it is,
        for restricted access only; None leaves it, empty asks there again."""
        name = _tidy_name(name)
        if not name:
            raise AuthError("Enter a name.", 422)
        session = next((s for s in self._db.list_sessions() if s["id"] == session_id), None)
        if session:
            session["name"] = name
            if person is not None and session["access"] == RESTRICTED:
                session["person"] = _tidy_name(person)
        if not session or not self._db.rename_session(session_id, name, session["person"], label(session)):
            raise AuthError("That browser is no longer signed in.", 404)
        return session

    def set_person(self, token: str | None, person: str) -> dict:
        """A browser with restricted access says whose it is, once; after
        that only full access can change it."""
        session = self.session(token)
        if not self._ask_name(session):
            raise AuthError("This browser has a name already.", 409)
        if not _tidy_name(person):
            raise AuthError("Enter your name.", 422)
        return self.rename_session(session["id"], session["name"], person)

    def end_session_by_id(self, session_id: str) -> None:
        if not self._db.delete_session(session_id):
            raise AuthError("That browser is no longer signed in.", 404)

    def end_other_sessions(self, token: str | None) -> int:
        """End every session but the one of `token`; returns how many."""
        return self._db.delete_sessions(keep=self._id_of(token))

    def end_session(self, token: str | None) -> None:
        self._db.delete_session(self._id_of(token))

    def _id_of(self, token: str | None) -> str:
        session = self._db.get_session(*token_keys(token)) if token else None
        return session["id"] if session else ""


def reset(db: Database) -> None:
    """Forget the password and end every session (the reset-password command).
    The one for restricted access stays: it opens nothing by itself while no
    main password is set."""
    db.delete_kv(PASSWORD_KEY)
    db.delete_sessions()
