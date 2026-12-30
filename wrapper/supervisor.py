#!/usr/bin/env python3
"""Supervisor for wrapper-lite.

Runs inside the wrapper container and does two things:

1. Keeps `wrapper-lite-rootless` serving on port 12340 whenever an Apple Music
   session exists, restarting it with a backoff if it exits.
2. Serves a small control API on port 12341 (Compose network only) so the
   Calavera app can report the wrapper's state and run the Apple ID sign-in.

Credentials: the password arrives in the body of `POST /login`, is handed to
wrapper-lite through a named pipe (see ARGS_PIPE) and is dropped as soon as
that process has read it. It is never written to disk, never logged, and never
returned by the API.

Every request must carry `Authorization: Bearer <token>`. The token is created
on first start in a volume shared with the app container.

The container runs as an unprivileged user. If the session volume holds files
it cannot write (volumes from Calavera 0.5.0 or older were written as root),
wrapper-lite is not started and the API reports the one-time fix instead.

Standard library only, so the image needs nothing beyond `python3`.

    python3 supervisor.py            run the supervisor (container entrypoint)
    python3 supervisor.py login      sign in from a terminal instead of the UI
"""
from __future__ import annotations

import collections
import errno
import getpass
import json
import os
import re
import secrets
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BIN = os.environ.get("WRAPPER_BIN", "/app/wrapper-lite-rootless")
APP_DIR = os.environ.get("WRAPPER_APP_DIR", "/app")
# wrapper-lite sees this directory as /data from inside its chroot.
DATA_DIR = os.environ.get("WRAPPER_DATA_DIR", "/app/rootfs/data")
BASE_DIR_IN_CHROOT = "/data"
TOKEN_FILE = os.environ.get("CONTROL_TOKEN_FILE", "/control/token")
API_PORT = int(os.environ.get("WRAPPER_PORT", "12340"))
CONTROL_PORT = int(os.environ.get("CONTROL_PORT", "12341"))
TWOFA_WINDOW_S = 600  # wrapper-lite waits this long for 2fa.txt
LOG_LINES = 200
# How often wrapper-lite asks Apple for a new music token: once a day, not
# every 30 minutes as it does by default. In Calavera only lyrics use that
# token; songs and their keys come from the session itself.
TOKEN_REFRESH_S = 24 * 3600

SESSION_FILE = os.path.join(DATA_DIR, "MUSIC_TOKEN")
TWOFA_FILE = os.path.join(DATA_DIR, "2fa.txt")
CODE_RE = re.compile(r"^\d{6}$")
# The sign-in's arguments, the Apple ID and password among them, reach lite
# through a named pipe it reads at start (LITE_ARGS_FILE, one argument per
# line), not its command line: every user of the host can read that
# (ps, /proc/<pid>/cmdline), for the minutes a sign-in waits for its code.
# The pipe is on the rootfs/etc RAM disk, so nothing is written to disk.
ARGS_PIPE = os.path.join(APP_DIR, "rootfs", "etc", ".login-args")
ARGS_PIPE_IN_CHROOT = "/etc/.login-args"
ARGS_PIPE_WAIT_S = 30
# Before wrapper-lite starts or signs in, this clock is compared with
# Apple's: a host that booted with its clock years off once left a session
# Apple refused from then on. music.apple.com: wrapper-lite needs it anyway.
CLOCK_URL = os.environ.get("WRAPPER_CLOCK_URL", "https://music.apple.com/")
CLOCK_TOLERANCE_S = 60
CLOCK_RETRY_S = 15
# How many quick exits of wrapper-lite in a row count as unhealthy.
HEALTH_MAX_RESTARTS = 3
# wrapper-lite logs the first characters of its tokens: "dev=eyJra...
# music=ApA..." and "using cached MUSIC_TOKEN (AkAsnrmK3s/IxG...)".
TOKEN_RE = re.compile(r"\b(dev|music)=[^\s)]+")
CACHED_TOKEN_RE = re.compile(r"(TOKEN \()[^)]*\)")
# Since c2d7f4e, /key logs each song's content key in full ("short
# contentKey: <base64>"), and its first bytes on the line before ("(head
# 000501c0)"). Key material: the first line is left out of the log, the
# bytes are taken out of the second.
KEY_LINE_RE = re.compile(r"\bshort contentKey: ")
KEY_HEAD_RE = re.compile(r"(\(head )[0-9a-f]+\)")


def redact_tokens(line: str) -> str:
    """`line` without the parts of tokens and keys wrapper-lite puts in its log."""
    return KEY_HEAD_RE.sub(r"\1…)", CACHED_TOKEN_RE.sub(r"\1…)", TOKEN_RE.sub(r"\1=…", line)))


def is_key_line(line: str) -> bool:
    """Whether `line` is wrapper-lite's log of a whole content key."""
    return bool(KEY_LINE_RE.search(line))


def ownership_problem() -> str | None:
    """Why this process cannot use its volumes, or None when it can.

    wrapper-lite rewrites its session files and the supervisor writes the 2FA
    code next to them, so every folder and file there must be writable.
    """
    if os.geteuid() == 0:
        return None
    blocked: list[str] = []
    for root, _dirs, files in os.walk(DATA_DIR):
        if not os.access(root, os.W_OK | os.X_OK):
            blocked.append(root)
        blocked += [p for p in (os.path.join(root, f) for f in files)
                    if not os.path.islink(p) and not os.access(p, os.W_OK)]
    control = os.path.dirname(TOKEN_FILE)
    if not os.path.exists(TOKEN_FILE) and not os.access(control, os.W_OK | os.X_OK):
        blocked.append(control)
    if not blocked:
        return None
    uid, gid = os.getuid(), os.getgid()
    return (
        f"The wrapper runs as user {uid} but cannot write {blocked[0]}"
        + (f" and {len(blocked) - 1} more" if len(blocked) > 1 else "")
        + ". Volumes from Calavera 0.5.0 or older were written as root. Fix it once, on the Docker host"
        f" in the Calavera folder: docker compose run --rm --no-deps --user 0 --cap-add CHOWN"
        f" --entrypoint chown wrapper -R {uid}:{gid} {DATA_DIR} {control}"
    )


def prepare_rootfs(app_dir: str = APP_DIR) -> None:
    """Create the empty file wrapper-lite's launcher mounts /dev/urandom over.
    The launcher opens it read-write first, so with a read-only image
    rootfs/dev is a RAM disk (compose.yaml) that starts empty."""
    path = os.path.join(app_dir, "rootfs", "dev", "urandom")
    try:
        if not os.path.exists(path):
            open(path, "a").close()
    except OSError as e:
        log(f"cannot create {path}: {e}")


def login_problem(password: str) -> str | None:
    """Why lite could not be given this password, if it cannot: it reads one
    argument per line and trims spaces and tabs at both ends."""
    if any(c in password for c in "\r\n\0"):
        return "Passwords with line breaks cannot be used."
    if password != password.rstrip(" \t"):
        return "Passwords that end in a space or tab cannot be used."
    return None


def hand_over_args(path: str, args: list[str], proc: subprocess.Popen, timeout: float = ARGS_PIPE_WAIT_S) -> bool:
    """Write `args`, one per line, into the named pipe at `path` once `proc`
    opens it to read; False if it exits or `timeout` passes first."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
            break
        except OSError as e:
            if e.errno != errno.ENXIO:  # ENXIO: no reader yet
                raise
        if proc.poll() is not None or time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    try:
        os.set_blocking(fd, True)
        data = memoryview("".join(f"{a}\n" for a in args).encode())
        while data:
            data = data[os.write(fd, data):]
    finally:
        os.close(fd)
    return True


def clock_offset(url: str = CLOCK_URL, timeout: float = 10) -> float:
    """Seconds this clock is ahead of the server at `url` (negative: behind),
    from its Date header. The certificate is not checked: with a clock years
    off that check fails, and the date is only compared, not trusted for
    anything else. Raises OSError or ValueError when there is no answer."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "calavera-supervisor"})
    sent = time.time()
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as resp:
            date = resp.headers.get("Date")
    except urllib.error.HTTPError as e:  # any answer carries the date
        date = e.headers.get("Date")
    received = time.time()
    if not date:
        raise ValueError("no Date header in the answer")
    return (sent + received) / 2 - parsedate_to_datetime(date).timestamp()


def describe_offset(seconds: float) -> str:
    """'3 days ahead of', '5 minutes behind' …"""
    amount = abs(seconds)
    for unit, size in (("year", 365 * 86400), ("day", 86400), ("hour", 3600), ("minute", 60)):
        if amount >= size:
            n = int(amount // size)
            break
    else:
        unit, n = "second", int(amount)
    return f"{n} {unit}{'' if n == 1 else 's'} {'ahead of' if seconds > 0 else 'behind'}"


def clock_problem(url: str = CLOCK_URL) -> str | None:
    """Why wrapper-lite should not start yet, or None if the clock is right."""
    try:
        offset = clock_offset(url)
    except (OSError, ValueError) as e:
        reason = getattr(e, "reason", None) or e
        return f"the clock cannot be checked: Apple did not answer ({reason})"
    if abs(offset) > CLOCK_TOLERANCE_S:
        return f"the clock is {describe_offset(offset)} Apple's"
    return None


def hardening_warnings(root: str = "/", proc_status: str = "/proc/self/status", mounts: str = "/proc/self/mounts") -> list[str]:
    """Options of compose.yaml that this container runs without. It cannot
    see seccomp or AppArmor being relaxed: wrapper-lite needs that."""
    warnings = []
    try:
        if not os.statvfs(root).f_flag & os.ST_RDONLY:
            warnings.append("the image is writable (read_only: true)")
        else:
            with open(mounts) as f:
                points = {line.split()[1] for line in f if line.split()[2] == "tmpfs"}
            for path in ("/app/rootfs/etc", "/app/rootfs/dev"):
                if path not in points:
                    warnings.append(f"no RAM disk on {path} (tmpfs)")
        with open(proc_status) as f:
            fields = dict(line.rstrip("\n").split(":\t", 1) for line in f if ":\t" in line)
        if fields.get("NoNewPrivs", "0").strip() != "1":
            warnings.append("processes can gain privileges (no-new-privileges:true)")
        if int(fields.get("CapBnd", "0").strip() or "0", 16):
            warnings.append("it has capabilities (cap_drop: ALL)")
        if os.getuid() == 0:
            warnings.append("it runs as root (the image's user is 10001)")
    except (OSError, ValueError) as e:
        warnings.append(f"the options could not be checked ({e})")
    return warnings


def log(msg: str) -> None:
    print(f"[supervisor] {msg}", flush=True)


# A decryption key handed out: wrapper-lite logs this only once Apple sent it.
KEY_OK_RE = re.compile(r"\badamId: \d+, uri: ")


class AuthWatch:
    """Notices in wrapper-lite's log that Apple no longer accepts the session.

    wrapper-lite keeps serving when that happens: its status still lists the
    storefronts, and only the downloads fail. Two signs are watched:

    token  a background refresh in which Apple sent no new music token, not
           on the second try either, so that the old one stays in use
           ("using cached MUSIC_TOKEN"); cleared by a refresh without that,
           or by a key: the next refresh may be a day away.
           "createMusicToken failed" alone is only the first try.
    key    Apple refused a decryption key ("Invalid CKC error"); cleared
           by the next key it hands out.

    "failed to get dev token" is not one of them: it happens now and then
    with a working session and is fixed by the next refresh. Signing in
    again clears both.
    """

    MESSAGES = {
        "token": "Apple did not renew the Apple Music session token.",
        "key": "Apple refused a decryption key.",
    }

    def __init__(self) -> None:
        self._problems: dict[str, float] = {}  # sign -> when first seen
        self._refresh_failed = False

    def feed(self, line: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if "background token refresh starting" in line:
            self._refresh_failed = False
        elif "using cached MUSIC_TOKEN" in line or "failed to get music token" in line:
            self._refresh_failed = True
            self._problems.setdefault("token", now)
        elif "background token refresh completed" in line:
            if not self._refresh_failed:
                self._problems.pop("token", None)
        elif "Invalid CKC error" in line:
            self._problems.setdefault("key", now)
        elif KEY_OK_RE.search(line):
            # Apple hands out keys only while it accepts the session.
            self._problems.clear()

    def reset(self) -> None:
        self._problems.clear()
        self._refresh_failed = False

    def state(self) -> dict:
        if not self._problems:
            return {"ok": True, "problem": None, "since": None}
        return {
            "ok": False,
            "problem": " ".join(self.MESSAGES[sign] for sign in ("token", "key") if sign in self._problems),
            "since": min(self._problems.values()),
        }


DIALOG_RE = re.compile(r"dialogHandler: \{title: (.*?), message: (.*?)\}?$")
# "Tap Reset to reset your account.": there is no such button here.
TAP_RE = re.compile(r"\s*\bTap [^.]*\.")
# What wrapper-lite says after every failure, whatever the reason, and what
# it says while all is well.
NOT_A_REASON = ("login failed", "failed to cache account info", "auth error: code=", "auth failed: response type",
                "2fa code into", "Code file detected")


class LoginWatch:
    """Finds in wrapper-lite's log why a sign-in failed.

    Its last line is the same for every failure. The reason comes earlier:
    in Apple's own words (a dialog, or the "server message"), or else as
    the first warning or error."""

    CHECK = "Check the Apple ID, password and code, then try again."

    def __init__(self) -> None:
        self.accepted = False  # Apple took the password and the code
        self._apple = ""
        self._warning = ""

    def feed(self, line: str) -> None:
        line = line.strip()
        dialog = DIALOG_RE.search(line)
        if dialog:
            title, message = (part.strip() for part in dialog.groups())
            if title != "Sign In":  # that one asks for the password
                self._apple = TAP_RE.sub("", message).strip() or title
        elif "server message: " in line:
            self._apple = self._apple or line.split("server message: ", 1)[1].strip()
        elif "login successful" in line:
            self.accepted = True
        elif "[WARN" in line or "[ERROR" in line or "failed" in line.lower():
            text = re.sub(r"^(\S+ \S+ )?\[\w+\s*\]\s*", "", line)
            if not any(known.lower() in text.lower() for known in NOT_A_REASON):
                self._warning = self._warning or text

    def message(self) -> str:
        if self.accepted:
            return ("Apple accepted the sign-in but issued no Apple Music token. Check that the subscription is active, "
                    "then try again later. The wrapper's log has the details.")
        if self._apple:
            said = f"Apple refused the sign-in: “{self._apple}”"
            if re.search(r"\b(disabled|locked)\b", self._apple, re.IGNORECASE):
                return f"{said} Your account can usually be unlocked at iforgot.apple.com. Sign in here again after that, not before."
            return f"{said} {self.CHECK}"
        if self._warning:
            return f"Sign-in failed ({self._warning}). {self.CHECK}"
        return f"Sign-in failed. {self.CHECK}"


class SavedSession:
    """The session files wrapper-lite deletes when a sign-in starts, before
    Apple has answered, to put them back if Apple refuses it. Kept in
    memory only. The rest of the session it leaves in place."""

    def __init__(self, data_dir: str = DATA_DIR) -> None:
        self._files: dict[str, bytes] = {}
        for name in ("MUSIC_TOKEN", "STOREFRONT_ID", "ANDROID_ID"):  # the last one follows the Apple ID entered
            path = os.path.join(data_dir, name)
            try:
                with open(path, "rb") as f:
                    self._files[path] = f.read()
            except OSError:
                pass
        self._whole = bool(self._files.get(os.path.join(data_dir, "MUSIC_TOKEN")))

    def restore(self) -> bool:
        """Put the files back; False if there was no session."""
        if not self._whole:
            return False
        # The music token comes last: with it, there is a session again.
        for path, content in reversed(self._files.items()):
            with open(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
                f.write(content)
            os.replace(path + ".tmp", path)
        return True


def delete_session(data_dir: str = DATA_DIR) -> None:
    """Delete every file of the Apple session, the token first: without it
    there is no session, also if a later file cannot be deleted. The folders
    stay. Raises OSError."""
    paths = [os.path.join(root, name) for root, _dirs, files in os.walk(data_dir) for name in files]
    token = os.path.join(data_dir, "MUSIC_TOKEN")
    for path in sorted(paths, key=lambda p: p != token):
        os.remove(path)


class Supervisor:
    """Owns the wrapper-lite processes and the state reported by the API."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._server: subprocess.Popen | None = None
        self._listening = False
        self._login_proc: subprocess.Popen | None = None
        self._login = {"state": "idle", "message": "", "twofa_deadline": None}
        self._logs: collections.deque[str] = collections.deque(maxlen=LOG_LINES)
        self._redact: str | None = None
        self._stopping = False
        self._signing_out = False
        self._restarts = 0
        self._problem: str | None = None
        # Why wrapper-lite waits for the clock (see clock_problem); None: it does not.
        self._clock: str | None = None
        # Kept across restarts of wrapper-lite: restarting does not repair a
        # session Apple refuses. Only a sign-in does.
        self._auth = AuthWatch()

    # -- state ---------------------------------------------------------------
    @staticmethod
    def has_session() -> bool:
        try:
            return os.path.getsize(SESSION_FILE) > 0
        except OSError:
            return False

    def check_volumes(self) -> None:
        problem = ownership_problem()
        with self._lock:
            if problem == self._problem:
                return
            self._problem = problem
        log(problem or "volumes are writable again")

    def snapshot(self) -> dict:
        with self._lock:
            if self._problem:
                phase = "needs_fix"
            elif self._login["state"] in ("running", "awaiting_2fa"):
                phase = self._login["state"] if self._login["state"] == "awaiting_2fa" else "logging_in"
            elif self._server and self._server.poll() is None:
                phase = "running" if self._listening else "starting"
            elif self._clock:
                phase = "waiting_for_clock"
            elif self.has_session():
                phase = "starting"
            else:
                phase = "no_session"
            return {
                "phase": phase,
                "session": self.has_session(),
                "problem": self._problem,
                "clock": self._clock,
                "restarts": self._restarts,
                "login": dict(self._login),
                "auth": self._auth.state(),
                "log_tail": list(self._logs)[-40:],
            }

    def _record(self, line: str) -> None:
        line = line.rstrip()
        if not line or is_key_line(line):
            return
        with self._lock:
            if self._redact:
                line = line.replace(self._redact, "********")
            line = redact_tokens(line)
            self._logs.append(line)
        print(f"[wrapper] {line}", flush=True)

    # -- serving process -----------------------------------------------------
    def serve_forever(self) -> None:
        """Keep the serving process alive while a session exists."""
        while not self._stopping:
            with self._lock:
                busy = self._signing_out or self._login["state"] in ("running", "awaiting_2fa")
                alive = self._server is not None and self._server.poll() is None
            if not (busy or alive):
                self.check_volumes()
            if busy or alive or self._problem or not self.has_session():
                time.sleep(1)
                continue
            if self._restarts:
                delay = min(60, 2 ** min(self._restarts, 6))
                log(f"wrapper-lite exited, restarting in {delay}s")
                time.sleep(delay)
                if self._stopping:
                    return
            if not self.wait_for_clock():
                return
            self._start_server()

    def wait_for_clock(self) -> bool:
        """Return once this clock agrees with Apple's; False if stopping first.
        Waits while Apple cannot be reached too: wrapper-lite cannot work
        then either, and the clock may still be wrong."""
        while not self._stopping:
            problem = clock_problem()
            with self._lock:
                changed, self._clock = problem != self._clock, problem
            if changed:
                log(f"waiting before starting wrapper-lite: {problem}" if problem else "the clock agrees with Apple's again")
            if problem is None:
                return True
            # A sign-in started meanwhile checks the clock itself.
            for _ in range(CLOCK_RETRY_S):
                if self._stopping:
                    return False
                time.sleep(1)
        return False

    def _start_server(self) -> None:
        with self._lock:
            if self._signing_out or self._login["state"] in ("running", "awaiting_2fa"):
                return
            if not self.has_session():  # signed out while this waited for the clock
                return
            self._listening = False
            started = time.monotonic()
            prepare_rootfs()
            proc = subprocess.Popen(
                [BIN, "--base-dir", BASE_DIR_IN_CHROOT, "--host", "0.0.0.0", "--port", str(API_PORT),
                 "--token-refresh-interval", str(TOKEN_REFRESH_S)],
                cwd=APP_DIR,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                start_new_session=True,
            )
            self._server = proc
        log("wrapper-lite started")

        def pump() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                with self._lock:
                    if "listening on" in line:
                        self._listening = True
                    was_ok = self._auth.state()["ok"]
                    self._auth.feed(line)
                    now_ok = self._auth.state()["ok"]
                self._record(line)
                if was_ok != now_ok:
                    log("Apple accepts the session again" if now_ok else "Apple refuses the session: sign in again")
            proc.wait()
            with self._lock:
                self._listening = False
                # A run that lasted a while counts as healthy: reset the backoff.
                self._restarts = 0 if time.monotonic() - started > 120 else self._restarts + 1

        threading.Thread(target=pump, daemon=True).start()

    def _stop_proc(self, proc: subprocess.Popen | None) -> None:
        """Stop a launcher and the child it forked into its own PID namespace.

        The launcher's signal handler kills that child, so it must get the
        chance to run: SIGTERM first, SIGKILL only as a last resort.
        """
        if proc is None or proc.poll() is not None:
            return
        for sig, wait in ((signal.SIGTERM, 8), (signal.SIGINT, 4), (signal.SIGKILL, 4)):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                return
            try:
                proc.wait(timeout=wait)
                return
            except subprocess.TimeoutExpired:
                continue

    # -- login -----------------------------------------------------------------
    def start_login(self, email: str, password: str) -> tuple[int, dict]:
        email = email.strip()
        if not email or not password:
            return 400, {"error": "Apple ID and password are required."}
        problem = login_problem(password)
        if problem:
            return 400, {"error": problem}
        problem = clock_problem()
        if problem:
            log(f"sign-in refused: {problem}")
            return 409, {"error": f"Signing in has to wait: {problem}. Set the server's clock right first (NTP)."}
        with self._lock:
            if self._problem:
                return 409, {"error": self._problem}
            if self._login["state"] in ("running", "awaiting_2fa"):
                return 409, {"error": "A sign-in is already in progress."}
            if self._signing_out:
                return 409, {"error": "Signing out is still in progress."}
            self._login = {"state": "running", "message": "Contacting Apple…", "twofa_deadline": None}
            self._redact = password
            server = self._server
        self._stop_proc(server)
        try:
            os.remove(TWOFA_FILE)
        except OSError:
            pass

        saved = SavedSession()
        args = ["--login", f"{email}:{password}", "--code-from-file", "--base-dir", BASE_DIR_IN_CHROOT]
        try:
            prepare_rootfs()
            try:
                os.remove(ARGS_PIPE)
            except FileNotFoundError:
                pass
            os.mkfifo(ARGS_PIPE, 0o600)
            # lite ignores its command line when LITE_ARGS_FILE is set; the
            # launcher only reads --base-dir from it.
            proc = subprocess.Popen(
                [BIN, "--base-dir", BASE_DIR_IN_CHROOT],
                env={**os.environ, "LITE_ARGS_FILE": ARGS_PIPE_IN_CHROOT},
                cwd=APP_DIR,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                start_new_session=True,
            )
        except OSError as e:
            try:
                os.remove(ARGS_PIPE)
            except OSError:
                pass
            with self._lock:
                self._login = {"state": "failed", "message": f"Could not start wrapper-lite: {e}", "twofa_deadline": None}
                self._redact = None
            return 500, {"error": self._login["message"]}
        del password
        with self._lock:
            self._login_proc = proc
        threading.Thread(target=self._feed_login, args=(proc, args), daemon=True).start()
        del args
        log("sign-in started")  # not the Apple ID: logs are often shared
        threading.Thread(target=self._watch_login, args=(proc, saved), daemon=True).start()
        return 202, {"ok": True}

    def _feed_login(self, proc: subprocess.Popen, args: list[str]) -> None:
        """Hand the sign-in's arguments to lite, then remove the pipe."""
        try:
            if not hand_over_args(ARGS_PIPE, args, proc):
                log("wrapper-lite did not read its sign-in arguments")
                self._stop_proc(proc)
        except OSError as e:
            log(f"cannot hand the sign-in to wrapper-lite: {e}")
            self._stop_proc(proc)
        finally:
            try:
                os.remove(ARGS_PIPE)
            except OSError:
                pass

    def _watch_login(self, proc: subprocess.Popen, saved: SavedSession) -> None:
        watch = LoginWatch()
        assert proc.stdout is not None
        for line in proc.stdout:
            self._record(line)
            watch.feed(line)
            if "2FA: true" in line:
                with self._lock:
                    self._login.update(
                        state="awaiting_2fa",
                        message="Enter the 6-digit code Apple sent to your devices.",
                        twofa_deadline=time.time() + TWOFA_WINDOW_S,
                    )
        rc = proc.wait()
        try:
            os.remove(TWOFA_FILE)
        except OSError:
            pass
        with self._lock:
            message = watch.message()
            if self._redact:
                message = message.replace(self._redact, "********")
            self._redact = None
            self._login_proc = None
            if rc == 0 and self.has_session():
                self._login = {"state": "succeeded", "message": "Signed in.", "twofa_deadline": None}
                self._restarts = 0
                self._auth.reset()
                log("sign-in succeeded")
            else:
                log(f"sign-in failed (exit code {rc})")
                # Once Apple accepted another sign-in, the old token no longer
                # fits the rest of the session.
                if not watch.accepted and self._restore(saved):
                    message += " The session from before is kept."
                self._login = {"state": "failed", "message": message, "twofa_deadline": None}
        # serve_forever() notices the idle state and starts the server again.

    def sign_out(self) -> tuple[int, dict]:
        """Stop wrapper-lite and delete the session. Apple is not told: the
        device stays in the account's list until it is removed there."""
        with self._lock:
            if self._problem:
                return 409, {"error": self._problem}
            if self._signing_out or self._login["state"] in ("running", "awaiting_2fa"):
                return 409, {"error": "A sign-in or sign-out is in progress."}
            self._signing_out = True
            server = self._server
        try:
            self._stop_proc(server)
            if server is not None and server.poll() is None:
                return 500, {"error": "The wrapper could not be stopped, so you are still signed in."}
            delete_session(DATA_DIR)
        except OSError as e:
            log(f"the session could not be deleted: {e}")
            return 500, {"error": f"The session could not be deleted completely: {e.strerror or e}."}
        finally:
            with self._lock:
                self._signing_out = False
        with self._lock:
            self._login = {"state": "idle", "message": "", "twofa_deadline": None}
            self._restarts = 0
            self._auth.reset()
        log("signed out: the Apple session is deleted")
        return 200, {"ok": True}

    @staticmethod
    def _restore(saved: SavedSession) -> bool:
        try:
            restored = saved.restore()
        except OSError as e:
            log(f"the session from before could not be put back: {e}")
            return False
        if restored:
            log("the session from before is put back")
        return restored

    def submit_code(self, code: str) -> tuple[int, dict]:
        code = code.strip()
        if not CODE_RE.match(code):
            return 400, {"error": "The code must be exactly 6 digits."}
        with self._lock:
            if self._login["state"] != "awaiting_2fa":
                return 409, {"error": "No sign-in is waiting for a code."}
            self._login.update(state="running", message="Verifying the code…", twofa_deadline=None)
        tmp = TWOFA_FILE + ".tmp"
        with open(tmp, "w") as f:
            f.write(code)
        os.replace(tmp, TWOFA_FILE)
        return 200, {"ok": True}

    def shutdown(self) -> None:
        self._stopping = True
        with self._lock:
            procs = [self._login_proc, self._server]
        for p in procs:
            self._stop_proc(p)


def load_token() -> str:
    try:
        with open(TOKEN_FILE) as f:
            token = f.read().strip()
        if token:
            return token
    except OSError:
        pass
    token = secrets.token_hex(32)
    tmp = TOKEN_FILE + ".tmp"
    try:
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        with open(tmp, "w") as f:
            f.write(token + "\n")
        # Readable by the app container, which runs as another unprivileged
        # user. The volume holding it is mounted into these two containers only.
        os.chmod(tmp, 0o644)
        os.replace(tmp, TOKEN_FILE)
    except PermissionError:
        log(ownership_problem() or f"cannot create {TOKEN_FILE}: permission denied")
        sys.exit(1)
    return token


def make_handler(sup: Supervisor, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "calavera-supervisor"

        def log_message(self, *_args) -> None:  # request logging is noise here
            pass

        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            supplied = self.headers.get("Authorization", "")
            if secrets.compare_digest(supplied, f"Bearer {token}"):
                return True
            self._send(401, {"error": "missing or invalid control token"})
            return False

        def _body(self) -> dict:
            length = min(int(self.headers.get("Content-Length") or 0), 8192)
            try:
                parsed = json.loads(self.rfile.read(length) or b"{}")
                return parsed if isinstance(parsed, dict) else {}
            except ValueError:
                return {}

        def do_GET(self) -> None:
            if not self._authorised():
                return
            if self.path == "/health":
                self._send(200, sup.snapshot())
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._authorised():
                return
            body = self._body()
            if self.path == "/login":
                self._send(*sup.start_login(str(body.get("email", "")), str(body.get("password", ""))))
            elif self.path == "/login/2fa":
                self._send(*sup.submit_code(str(body.get("code", ""))))
            elif self.path == "/logout":
                self._send(*sup.sign_out())
            else:
                self._send(404, {"error": "not found"})

    return Handler


def run() -> None:
    token = load_token()
    for warning in hardening_warnings():
        log(f"not as in compose.yaml: {warning}")
    sup = Supervisor()
    sup.check_volumes()
    httpd = ThreadingHTTPServer(("0.0.0.0", CONTROL_PORT), make_handler(sup, token))

    def stop(_signum, _frame) -> None:
        log("stopping")
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threading.Thread(target=sup.serve_forever, daemon=True).start()
    log(f"control API on :{CONTROL_PORT}; session {'found' if sup.has_session() else 'missing: sign in from the Calavera UI'}")
    try:
        httpd.serve_forever()
    finally:
        sup.shutdown()


def health_problem(snapshot: dict) -> str | None:
    """Why the wrapper is unhealthy, from the supervisor's state; None if it is
    not. Not being signed in yet is healthy: there is nothing wrong to fix."""
    phase = snapshot.get("phase")
    if phase == "needs_fix":
        return snapshot.get("problem") or "the volumes are not writable"
    if phase == "waiting_for_clock":
        return f"waiting for the clock: {snapshot.get('clock')}"
    if not (snapshot.get("auth") or {}).get("ok", True):
        return f"Apple refuses the session: {snapshot['auth'].get('problem')}"
    if snapshot.get("restarts", 0) >= HEALTH_MAX_RESTARTS:
        return f"wrapper-lite keeps exiting ({snapshot['restarts']} times in a row)"
    return None


def cli_health() -> int:
    """Docker's health check: `python3 /app/supervisor.py health`. Prints the
    state, or why it is unhealthy (docker inspect shows it); exit 1 then."""
    try:
        with open(TOKEN_FILE) as f:  # only read: load_token() would make one
            token = f.read().strip()
        req = urllib.request.Request(f"http://127.0.0.1:{CONTROL_PORT}/health", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            snapshot = json.loads(resp.read())
    except (OSError, ValueError) as e:
        print(f"unhealthy: the supervisor does not answer ({e})")
        return 1
    problem = health_problem(snapshot)
    print(f"unhealthy: {problem}" if problem else f"healthy: {snapshot.get('phase')}")
    return 1 if problem else 0


def cli_login() -> int:
    """Terminal sign-in: `docker compose exec wrapper python3 /app/supervisor.py login`."""
    token = load_token()

    def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{CONTROL_PORT}{path}",
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    email = input("Apple ID (email): ")
    status, body = call("POST", "/login", {"email": email, "password": getpass.getpass("Password (input hidden): ")})
    if status != 202:
        print(body.get("error", f"sign-in could not be started (HTTP {status})"), file=sys.stderr)
        return 1
    asked = False
    while True:
        time.sleep(1)
        login = call("GET", "/health")[1].get("login", {})
        if login.get("state") == "awaiting_2fa" and not asked:
            asked = True
            status, body = call("POST", "/login/2fa", {"code": input("2FA code: ")})
            if status != 200:
                print(body.get("error", "code rejected"), file=sys.stderr)
                asked = False
        elif login.get("state") == "succeeded":
            print("Signed in.")
            return 0
        elif login.get("state") == "failed":
            print(login.get("message", "Sign-in failed."), file=sys.stderr)
            return 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "login":
        sys.exit(cli_login())
    if len(sys.argv) > 1 and sys.argv[1] == "health":
        sys.exit(cli_health())
    run()
