"""Tests for the supervisor's watch on the Apple session. Standard library only:

    python3 -m unittest discover -s wrapper
"""
import unittest
import unittest.mock

import os
import subprocess
import sys
import tempfile

import threading
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import supervisor
from supervisor import (AuthWatch, LoginWatch, SavedSession, clock_offset, clock_problem, describe_offset, hand_over_args,
                        hardening_warnings, health_problem, is_key_line, login_problem, prepare_rootfs, redact_tokens)

# wrapper-lite's log, as it was when Apple stopped accepting a session.
REFRESH_REFUSED = """\
[INFO ] background token refresh starting
[WARN ] createMusicToken failed: no music_token in response
[WARN ] using cached MUSIC_TOKEN (AkAsnrmK3s/IxG...)
[INFO ] token cache saved
[INFO ] background token refresh completed"""
REFRESH_RETRIED = """\
[INFO ] background token refresh starting
[WARN ] createMusicToken failed, retrying with a fresh dev token
[INFO ] token cache saved
[INFO ] background token refresh completed"""
REFRESH_OK = """\
[INFO ] background token refresh starting
[INFO ] token cache saved
[INFO ] background token refresh completed"""
DEV_TOKEN_HICCUP = """\
[INFO ] background token refresh starting
[WARN ] failed to get dev token
[WARN ] background token refresh failed"""
KEY_REFUSED = """\
[INFO ] request: GET /key?adamId=1440783123&uri=skd%3A%2F%2Fitunes.apple.com%2Fp1488041010%2Fc23
[ERROR] handler exception: Invalid CKC error."""
KEY_OK = """\
[INFO ] request: GET /key?adamId=434543346&uri=skd%3A%2F%2Fitunes.apple.com%2Fp1484015880%2Fc23
[INFO ] adamId: 434543346, uri: skd://itunes.apple.com/p1484015880/c23"""


def watch(*chunks: str) -> AuthWatch:
    w = AuthWatch()
    for n, chunk in enumerate(chunks):
        for line in chunk.splitlines():
            w.feed(line, now=float(n))
    return w


class AuthWatchTest(unittest.TestCase):
    def test_a_working_session_is_ok(self):
        self.assertEqual(watch(REFRESH_OK, KEY_OK).state(), {"ok": True, "problem": None, "since": None})

    def test_a_refused_token_refresh_is_a_problem_although_the_refresh_completes(self):
        state = watch(REFRESH_OK, REFRESH_REFUSED).state()
        self.assertFalse(state["ok"])
        self.assertIn("session token", state["problem"])
        self.assertEqual(state["since"], 1.0)

    def test_the_problem_stays_while_refreshes_keep_failing(self):
        state = watch(REFRESH_REFUSED, REFRESH_REFUSED, REFRESH_REFUSED).state()
        self.assertFalse(state["ok"])
        self.assertEqual(state["since"], 0.0)

    def test_a_good_refresh_clears_the_token_problem(self):
        self.assertTrue(watch(REFRESH_REFUSED, REFRESH_OK).state()["ok"])

    def test_a_refresh_that_worked_on_the_second_try_is_ok(self):
        self.assertTrue(watch(REFRESH_OK, REFRESH_RETRIED).state()["ok"])
        self.assertTrue(watch(REFRESH_REFUSED, REFRESH_RETRIED).state()["ok"])

    def test_a_dev_token_hiccup_is_not_a_problem(self):
        self.assertTrue(watch(DEV_TOKEN_HICCUP, REFRESH_OK).state()["ok"])
        self.assertTrue(watch(DEV_TOKEN_HICCUP).state()["ok"])

    def test_a_refused_key_is_a_problem_until_a_key_is_handed_out(self):
        state = watch(KEY_REFUSED).state()
        self.assertFalse(state["ok"])
        self.assertIn("decryption key", state["problem"])
        self.assertFalse(watch(KEY_REFUSED, REFRESH_OK).state()["ok"])
        self.assertTrue(watch(KEY_REFUSED, KEY_OK).state()["ok"])

    def test_a_key_handed_out_clears_a_refused_refresh(self):
        self.assertTrue(watch(REFRESH_REFUSED, KEY_OK).state()["ok"])
        self.assertTrue(watch(REFRESH_REFUSED, KEY_REFUSED, KEY_OK).state()["ok"])

    def test_both_signs_are_reported(self):
        state = watch(REFRESH_REFUSED, KEY_REFUSED).state()
        self.assertIn("session token", state["problem"])
        self.assertIn("decryption key", state["problem"])

    def test_signing_in_again_clears_everything(self):
        w = watch(REFRESH_REFUSED, KEY_REFUSED)
        w.reset()
        self.assertTrue(w.state()["ok"])


if __name__ == "__main__":
    unittest.main()


# wrapper-lite's log of a sign-in to an account Apple had locked.
DISABLED = """\
2026-12-30 09:41:28.932 [INFO ] logging in...
2026-12-30 09:41:28.933 [INFO ] credentialHandler: {title: , message: , 2FA: false}
2026-12-30 09:41:29.764 [INFO ] dialogHandler: {title: Your account is disabled., message: This Apple Account has been disabled for security reasons. Tap Reset to reset your account.}
2026-12-30 09:41:29.764 [INFO ] button 0x7f42c91049d8: Cancel
2026-12-30 09:41:29.764 [WARN ] server message: Your account is disabled.
2026-12-30 09:41:29.764 [WARN ] auth error: code=-918229656, message=iTunesStoreErrorCategory
2026-12-30 09:41:29.764 [ERROR] login failed
2026-12-30 09:41:29.767 [ERROR] failed to cache account info"""


def why(log: str) -> str:
    w = LoginWatch()
    for line in log.splitlines():
        w.feed(line)
    return w.message()


class LoginWatchTest(unittest.TestCase):
    def test_a_locked_account_is_named_in_apples_words(self):
        message = why(DISABLED)
        self.assertIn("“This Apple Account has been disabled for security reasons.”", message)
        self.assertIn("iforgot.apple.com", message)
        self.assertNotIn("Tap", message)
        self.assertNotIn("password", message)

    def test_a_server_message_without_a_dialog(self):
        message = why("x y [INFO ] dialogHandler: {title: Sign In, message: }\nx y [WARN ] server message: AMD-Action::SP\nx y [ERROR] login failed")
        self.assertIn("“AMD-Action::SP”", message)
        self.assertIn("Check the Apple ID", message)

    def test_a_code_that_never_came(self):
        message = why("a b [WARN ] Enter your 2FA code into /data/2fa.txt\na b [WARN ] 2FA code timeout (600s), aborting login\n"
                      "a b [ERROR] failed to cache account info")
        self.assertIn("(2FA code timeout (600s), aborting login)", message)

    def test_accepted_without_a_token_does_not_blame_the_password(self):
        message = why("a b [INFO ] login successful\na b [WARN ] failed to get dev token\na b [ERROR] failed to cache account info")
        self.assertIn("Apple accepted the sign-in", message)
        self.assertNotIn("password", message)

    def test_no_reason_at_all(self):
        self.assertEqual(why("a b [ERROR] login failed\na b [ERROR] failed to cache account info"), f"Sign-in failed. {LoginWatch.CHECK}")


# Stands in for lite's sign-in: deletes the session as lite does, then prints
# what is in the file named "says" and may leave a new token.
FAKE_LITE = """#!{python}
import os
data = {data!r}
open(os.environ["LITE_ARGS_FILE"]).read()
for name in ("MUSIC_TOKEN", "STOREFRONT_ID"):
    if os.path.exists(os.path.join(data, name)):
        os.remove(os.path.join(data, name))
open(os.path.join(data, "ANDROID_ID"), "w").write("new id")
said = open({says!r}).read()
print(said)
if "account info cached" in said:
    open(os.path.join(data, "MUSIC_TOKEN"), "w").write("new")
"""


class SignInTest(unittest.TestCase):
    """A whole sign-in, with a stand-in for wrapper-lite that exits with 0
    whatever happened, as its launcher does."""

    def sign_in(self, says: str, before: dict[str, str]) -> tuple[dict, dict[str, str]]:
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            os.makedirs(data)
            os.makedirs(os.path.join(tmp, "rootfs", "dev"))
            for name, content in before.items():
                with open(os.path.join(data, name), "w") as f:
                    f.write(content)
            with open(os.path.join(tmp, "says"), "w") as f:
                f.write(says)
            binary, pipe = os.path.join(tmp, "lite"), os.path.join(tmp, "args")
            with open(binary, "w") as f:
                f.write(FAKE_LITE.format(python=sys.executable, data=data, says=os.path.join(tmp, "says")))
            os.chmod(binary, 0o755)
            changed = {
                "BIN": binary, "APP_DIR": tmp, "DATA_DIR": data, "ARGS_PIPE": pipe, "ARGS_PIPE_IN_CHROOT": pipe,
                "SESSION_FILE": os.path.join(data, "MUSIC_TOKEN"), "TWOFA_FILE": os.path.join(data, "2fa.txt"),
                "clock_problem": lambda: None, "SavedSession": lambda: SavedSession(data), "prepare_rootfs": lambda: None,
            }
            with unittest.mock.patch.multiple(supervisor, **changed):
                s = supervisor.Supervisor()
                self.assertEqual(s.start_login("someone@example.com", "secret")[0], 202)
                deadline = time.monotonic() + 10
                while s.snapshot()["login"]["state"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.02)
                login = s.snapshot()["login"]
            files = {}
            for name in os.listdir(data):
                with open(os.path.join(data, name)) as f:
                    files[name] = f.read()
            return login, files

    BEFORE = {"MUSIC_TOKEN": "old", "STOREFRONT_ID": "143443", "ANDROID_ID": "old id"}

    def test_a_refused_sign_in_keeps_the_session(self):
        login, files = self.sign_in(DISABLED, self.BEFORE)
        self.assertEqual(login["state"], "failed")
        self.assertIn("The session from before is kept.", login["message"])
        self.assertEqual(files, self.BEFORE)

    def test_without_a_session_there_is_nothing_to_keep(self):
        login, files = self.sign_in(DISABLED, {})
        self.assertEqual(login["state"], "failed")
        self.assertNotIn("kept", login["message"])
        self.assertNotIn("MUSIC_TOKEN", files)

    def test_an_accepted_sign_in_replaces_it(self):
        login, files = self.sign_in("a b [INFO ] login successful\na b [INFO ] account info cached successfully", self.BEFORE)
        self.assertEqual(login["state"], "succeeded")
        self.assertEqual((files["MUSIC_TOKEN"], files["ANDROID_ID"]), ("new", "new id"))

    def test_an_old_token_is_not_mixed_with_a_sign_in_apple_accepted(self):
        login, files = self.sign_in("a b [INFO ] login successful\na b [ERROR] failed to cache account info", self.BEFORE)
        self.assertEqual(login["state"], "failed")
        self.assertNotIn("MUSIC_TOKEN", files)


class ServingTest(unittest.TestCase):
    def test_the_token_is_refreshed_once_a_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = os.path.join(tmp, "lite")
            with open(binary, "w") as f:
                f.write(f"#!{sys.executable}\nimport sys; print(' '.join(sys.argv[1:]))\n")
            os.chmod(binary, 0o755)
            session = os.path.join(tmp, "MUSIC_TOKEN")
            with unittest.mock.patch.multiple(supervisor, BIN=binary, APP_DIR=tmp, SESSION_FILE=session, prepare_rootfs=lambda: None):
                s = supervisor.Supervisor()
                s._start_server()
                self.assertIsNone(s._server)  # not without a session
                with open(session, "w") as f:
                    f.write("token")
                s._start_server()
                s._server.wait(timeout=10)
                deadline = time.monotonic() + 5
                while not s.snapshot()["log_tail"] and time.monotonic() < deadline:
                    time.sleep(0.02)
            self.assertIn("--token-refresh-interval 86400", s.snapshot()["log_tail"][0])


class SignOutTest(unittest.TestCase):
    FILES = ("MUSIC_TOKEN", "DEV_TOKEN", "adi.pb", "mpl_db/kvs.sqlitedb")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = os.path.join(folder.name, "data")
        os.makedirs(os.path.join(self.data, "mpl_db"))
        for name in self.FILES:
            with open(os.path.join(self.data, name), "w") as f:
                f.write("x")
        self.outside = os.path.join(folder.name, "outside")
        os.makedirs(self.outside)
        with open(os.path.join(self.outside, "keep"), "w") as f:
            f.write("x")
        os.symlink(self.outside, os.path.join(self.data, "link"))
        patched = unittest.mock.patch.multiple(supervisor, DATA_DIR=self.data, SESSION_FILE=os.path.join(self.data, "MUSIC_TOKEN"))
        patched.start()
        self.addCleanup(patched.stop)
        self.s = supervisor.Supervisor()

    def test_it_stops_the_wrapper_and_deletes_the_session(self):
        self.s._server = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        for line in REFRESH_REFUSED.splitlines():
            self.s._auth.feed(line)
        self.assertEqual(self.s.sign_out(), (200, {"ok": True}))
        self.assertIsNotNone(self.s._server.poll())
        self.assertEqual([f for _r, _d, files in os.walk(self.data) for f in files], [])
        self.assertTrue(os.path.isdir(os.path.join(self.data, "mpl_db")))
        self.assertTrue(os.path.exists(os.path.join(self.outside, "keep")))
        state = self.s.snapshot()
        self.assertEqual((state["phase"], state["session"], state["auth"]["ok"]), ("no_session", False, True))

    def test_not_during_a_sign_in(self):
        self.s._login["state"] = "awaiting_2fa"
        self.assertEqual(self.s.sign_out()[0], 409)
        self.assertTrue(self.s.has_session())

    def test_a_file_that_stays_is_reported_but_the_token_is_gone(self):
        remove = os.remove

        def stubborn(path):
            if path.endswith("adi.pb"):
                raise PermissionError(13, "Permission denied")
            remove(path)

        with unittest.mock.patch("supervisor.os.remove", stubborn):
            status, body = self.s.sign_out()
        self.assertEqual(status, 500)
        self.assertIn("Permission denied", body["error"])
        self.assertFalse(self.s.has_session())
        self.assertEqual(self.s.sign_out()[0], 200)  # and it can be tried again


class RedactTest(unittest.TestCase):
    def test_token_parts_are_left_out(self):
        self.assertEqual(redact_tokens("[INFO ] tokens dev=eyJraWQ.x music=ApAbc)"), "[INFO ] tokens dev=… music=…)")
        self.assertEqual(redact_tokens("[WARN ] using cached MUSIC_TOKEN (AkAsnrmK3s/IxG...)"), "[WARN ] using cached MUSIC_TOKEN (…)")
        self.assertEqual(redact_tokens(KEY_OK.splitlines()[1]), KEY_OK.splitlines()[1])

    def test_content_keys_are_left_out(self):
        head = "[INFO ] contentKey: long=604 chars, short=452 bytes (head 000501c0)"
        self.assertEqual(redact_tokens(head), "[INFO ] contentKey: long=604 chars, short=452 bytes (head …)")
        self.assertTrue(is_key_line("2026-12-08 19:12:53.575 [INFO ] short contentKey: AAUBwAAAAQ+abc/xyz=="))
        self.assertFalse(is_key_line(head))
        self.assertFalse(is_key_line(KEY_OK.splitlines()[1]))


class RootfsTest(unittest.TestCase):
    def test_the_urandom_placeholder_is_created_once(self):
        with tempfile.TemporaryDirectory() as app:
            os.makedirs(os.path.join(app, "rootfs", "dev"))
            path = os.path.join(app, "rootfs", "dev", "urandom")
            prepare_rootfs(app)
            self.assertTrue(os.path.isfile(path))
            prepare_rootfs(app)  # already there: left alone
            self.assertEqual(os.path.getsize(path), 0)


# Stands in for lite: opens the pipe named in LITE_ARGS_FILE and prints what it read.
READER = "import os; print(open(os.environ['LITE_ARGS_FILE']).read(), end='')"


class LoginArgsTest(unittest.TestCase):
    def test_the_arguments_go_through_the_pipe_not_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipe = os.path.join(tmp, "args")
            os.mkfifo(pipe, 0o600)
            args = ["--login", "someone@example.com:pass word", "--code-from-file"]
            proc = subprocess.Popen([sys.executable, "-c", READER], env={**os.environ, "LITE_ARGS_FILE": pipe},
                                    stdout=subprocess.PIPE, text=True)
            self.assertTrue(hand_over_args(pipe, args, proc, timeout=10))
            out, _ = proc.communicate(timeout=10)
            self.assertEqual(out.splitlines(), args)
            self.assertNotIn("pass word", " ".join(proc.args))

    def test_a_reader_that_exits_first_is_given_up_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipe = os.path.join(tmp, "args")
            os.mkfifo(pipe, 0o600)
            proc = subprocess.Popen([sys.executable, "-c", "pass"])
            proc.wait()
            self.assertFalse(hand_over_args(pipe, ["--login", "a:b"], proc, timeout=10))

    def test_passwords_lite_would_change_are_refused(self):
        self.assertIsNone(login_problem("in the middle is fine"))
        self.assertIsNone(login_problem(" leading is fine"))
        for bad in ("ends in space ", "ends in tab\t", "two\nlines", "cr\r", "nul\0"):
            self.assertIsNotNone(login_problem(bad), bad)


def date_server(offset: float, status: int = 200) -> ThreadingHTTPServer:
    """A server whose Date header is `offset` seconds after this clock."""
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response_only(status)
            self.send_header("Date", formatdate(time.time() + offset, usegmt=True))
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class ClockTest(unittest.TestCase):
    def check(self, offset: float, status: int = 200):
        server = date_server(offset, status)
        try:
            url = f"http://127.0.0.1:{server.server_port}/"
            return clock_offset(url), clock_problem(url)
        finally:
            server.shutdown()
            server.server_close()

    def test_a_right_clock_is_no_problem(self):
        measured, problem = self.check(0)
        self.assertLess(abs(measured), 2)
        self.assertIsNone(problem)

    def test_a_clock_years_ahead_waits(self):
        measured, problem = self.check(-10 * 365 * 86400)  # Apple's date is ten years earlier
        self.assertGreater(measured, 9 * 365 * 86400)
        self.assertEqual(problem, "the clock is 10 years ahead of Apple's")

    def test_a_clock_minutes_behind_waits(self):
        self.assertEqual(self.check(5 * 60 + 3)[1], "the clock is 5 minutes behind Apple's")

    def test_an_error_page_still_carries_the_date(self):
        self.assertIsNone(self.check(0, status=403)[1])

    def test_no_answer_waits_too(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as unused:
            port = unused.server_port
        problem = clock_problem(f"http://127.0.0.1:{port}/")
        self.assertTrue(problem.startswith("the clock cannot be checked"), problem)

    def test_offsets_read_well(self):
        self.assertEqual(describe_offset(1), "1 second ahead of")
        self.assertEqual(describe_offset(-90), "1 minute behind")
        self.assertEqual(describe_offset(2 * 86400 + 5), "2 days ahead of")


OK_AUTH = {"ok": True, "problem": None, "since": None}


class HealthTest(unittest.TestCase):
    def test_states_that_are_healthy(self):
        for phase in ("running", "starting", "no_session", "logging_in", "awaiting_2fa"):
            self.assertIsNone(health_problem({"phase": phase, "auth": OK_AUTH, "restarts": 0}), phase)

    def test_states_that_are_not(self):
        self.assertIn("not writable", health_problem({"phase": "needs_fix", "problem": "not writable", "auth": OK_AUTH}))
        self.assertIn("clock", health_problem({"phase": "waiting_for_clock", "clock": "the clock is 1 day ahead of Apple's", "auth": OK_AUTH}))
        self.assertIn("refuses", health_problem({"phase": "running", "auth": {"ok": False, "problem": "no token"}}))
        self.assertIn("keeps exiting", health_problem({"phase": "starting", "auth": OK_AUTH, "restarts": 3}))


class HardeningTest(unittest.TestCase):
    def warnings(self, status: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "status")
            with open(path, "w") as f:
                f.write(status)
            return hardening_warnings(root=tmp, proc_status=path, mounts=path)

    def test_missing_options_are_named(self):
        found = self.warnings("NoNewPrivs:\t0\nCapBnd:\t00000000a80425fb\n")
        self.assertIn("the image is writable (read_only: true)", found)
        self.assertIn("processes can gain privileges (no-new-privileges:true)", found)
        self.assertIn("it has capabilities (cap_drop: ALL)", found)

    def test_options_that_are_set_are_not_named(self):
        found = self.warnings("NoNewPrivs:\t1\nCapBnd:\t0000000000000000\n")
        self.assertFalse([w for w in found if "privileges" in w or "capabilities" in w], found)
