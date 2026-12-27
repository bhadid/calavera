"""Behind a reverse proxy: whose wrong passwords count together, and whose
X-Forwarded-For is believed."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from calavera import auth as auth_module
from calavera import proxy
from calavera.auth import MAX_FAILURES, MAX_FAILURES_RESTRICTED_ONLY, Auth, AuthError
from calavera.config import ConfigError, load, proxies
from calavera.db import Database
from calavera.proxy import client_key

from test_restricted import MAIN, SECOND, make_app, quick  # noqa: F401 (quick: a fixture)

PROXY = "172.20.0.2"
MARK = {"X-Calavera-Access": "restricted"}


def attempt(app, password="a guess", peer=PROXY, forwarded=None, **headers):
    http = TestClient(app, base_url="http://localhost", client=(peer, 5000))
    if forwarded is not None:
        headers["X-Forwarded-For"] = forwarded
    return http.post("/api/auth/login", json={"password": password}, headers=headers).status_code


def lock(app, **how):
    assert [attempt(app, **how) for _ in range(MAX_FAILURES + 1)] == [401] * MAX_FAILURES + [429]


# -- the setting -------------------------------------------------------------------------
def test_the_setting(monkeypatch):
    assert proxies("") == proxies(" , ") == ()
    assert proxies("192.168.1.5, 172.20.0.0/16,fd00::/8") == ("192.168.1.5/32", "172.20.0.0/16", "fd00::/8")
    monkeypatch.delenv("CALAVERA_TRUSTED_PROXIES", raising=False)
    assert load().trusted_proxies == ()
    monkeypatch.setenv("CALAVERA_TRUSTED_PROXIES", PROXY)
    assert load().trusted_proxies == (f"{PROXY}/32",)


@pytest.mark.parametrize("value", ["*", "caddy", "0.0.0.0/0", "::/0", "192.168.1.5/24", "192.168.1", "10.0.0.1 10.0.0.2", f"{PROXY},*"])
def test_a_wrong_setting_stops_the_start(value):
    with pytest.raises(ConfigError, match="TRUSTED_PROXIES"):
        proxies(value)


# -- whose address counts ------------------------------------------------------------------
@pytest.mark.parametrize("host, key", [
    ("192.168.1.7", "192.168.1.7"), ("::ffff:192.168.1.7", "192.168.1.7"),
    ("2001:db8:1:2::7", "2001:db8:1:2::/64"), ("2001:db8:1:2:ffff::1", "2001:db8:1:2::/64"), ("2001:db8:1:3::7", "2001:db8:1:3::/64"),
    ("fe80::1%eth0", "fe80::/64"), ("garbage", "unknown"), ("", "unknown"), (None, "unknown"),
])
def test_client_key(host, key):
    assert client_key(host) == key


def test_visitors_behind_a_trusted_proxy_count_apart(tmp_path):
    app = make_app(tmp_path, trusted_proxies=(f"{PROXY}/32",))
    lock(app, forwarded="192.168.1.10")
    assert attempt(app, MAIN, forwarded="192.168.1.10") == 429
    assert attempt(app, MAIN, forwarded="192.168.1.11") == 200


def test_what_a_visitor_puts_in_front_does_not_count(tmp_path):
    app = make_app(tmp_path, trusted_proxies=(f"{PROXY}/32", "10.0.0.0/8"))
    codes = [attempt(app, forwarded=f"6.6.6.{i}, 192.168.1.10, 10.0.0.3") for i in range(MAX_FAILURES + 1)]
    assert codes == [401] * MAX_FAILURES + [429]


def test_values_that_are_no_address_count_as_one(tmp_path):
    app = make_app(tmp_path, trusted_proxies=(f"{PROXY}/32",))
    assert [attempt(app, forwarded=f"garbage{i}") for i in range(MAX_FAILURES + 1)][-1] == 429


@pytest.mark.parametrize("trusted, peer", [((), PROXY), ((), "127.0.0.1"), (("172.20.0.9/32",), PROXY)])
def test_nobody_else_is_believed(tmp_path, trusted, peer):
    app = make_app(tmp_path, trusted_proxies=trusted)
    codes = [attempt(app, peer=peer, forwarded=f"192.168.1.{i}") for i in range(MAX_FAILURES + 1)]
    assert codes == [401] * MAX_FAILURES + [429]


def test_the_log_names_a_proxy_that_is_not_trusted_once(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(proxy, "HINTS", 3)
    app = make_app(tmp_path, trusted_proxies=("172.20.0.9/32",))

    def ask(peer, **headers):
        TestClient(app, base_url="http://localhost", client=(peer, 1)).get("/api/health", headers=headers)

    ask("172.20.0.9", **{"X-Forwarded-For": "192.168.1.10"})  # trusted
    ask("172.20.0.4")                                         # does not send it
    assert "TRUSTED_PROXIES" not in capsys.readouterr().err
    for _ in range(3):
        ask(PROXY, **{"X-Forwarded-For": "192.168.1.10"})
    said = capsys.readouterr().err
    assert said.count("TRUSTED_PROXIES") == 1 and PROXY in said and "192.168.1.10" not in said
    for i in range(10, 20):
        ask(f"172.20.0.{i}", **{"X-Forwarded-For": "192.168.1.10"})
    assert capsys.readouterr().err.count("TRUSTED_PROXIES") == 2  # three in all


# -- the restricted entrance -----------------------------------------------------------------
def test_the_restricted_entrance_locks_nobody_out_of_the_main_one(tmp_path):
    app = make_app(tmp_path)  # one address for everyone: the worst case
    lock(app, **MARK)
    assert attempt(app, SECOND, **MARK) == 429
    assert attempt(app, MAIN) == 200


def test_the_main_one_locks_nobody_out_of_the_restricted_one(tmp_path):
    app = make_app(tmp_path)
    lock(app)
    assert attempt(app, SECOND, **MARK) == 200


def test_the_restricted_entrance_has_a_limit_for_all_together(tmp_path):
    app = make_app(tmp_path, trusted_proxies=(f"{PROXY}/32",))
    assert attempt(app, SECOND, forwarded="192.168.1.200", **MARK) == 200  # a right one does not count
    codes = [attempt(app, forwarded=f"192.168.1.{i}", **MARK) for i in range(MAX_FAILURES_RESTRICTED_ONLY + 1)]
    assert codes == [401] * MAX_FAILURES_RESTRICTED_ONLY + [429]
    assert attempt(app, SECOND, forwarded="192.168.1.201", **MARK) == 429
    # The main sign-in has no such limit: it could lock its owner out.
    assert all(attempt(app, forwarded=f"192.168.1.{i}") == 401 for i in range(MAX_FAILURES_RESTRICTED_ONLY + 1))
    assert attempt(app, MAIN, forwarded="192.168.1.201") == 200


def test_the_limit_for_all_together_ends(tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth_module.time, "monotonic", lambda: now[0])
    auth = Auth(Database(None), env_password=MAIN, env_restricted=SECOND)
    for i in range(MAX_FAILURES_RESTRICTED_ONLY):
        now[0] += 1
        with pytest.raises(AuthError, match="Wrong password"):
            auth.login("a guess", str(i), restricted_only=True)
    with pytest.raises(AuthError, match="Try again in 5 minutes"):
        auth.login(SECOND, "me", restricted_only=True)
    now[0] = 1001 + auth_module.FAILURE_WINDOW + 0.5  # the first one no longer counts
    assert auth.login(SECOND, "me", restricted_only=True)


def test_two_passwords_at_most_are_hashed_at_once(monkeypatch):
    running, most, guard = [0], [0], threading.Lock()

    def scrypt(*_args, **_kwargs):
        with guard:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.02)
        with guard:
            running[0] -= 1
        return b""

    monkeypatch.setattr(auth_module.hashlib, "scrypt", scrypt)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: auth_module.hash_password("x", b"salt"), range(8)))
    assert most[0] == 2
