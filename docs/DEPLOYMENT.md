# Deploying Calavera

Everything needed to put Calavera on a server, check that it works, keep it
up to date, and take it down again. It is written so that a person or an
automated agent can follow it from a fresh host to a working install
without further questions, except for the values in the first section,
which belong to your network and are not in this repository.

- [Before you start](#before-you-start)
- [1. Prepare the host](#1-prepare-the-host)
- [2. Install](#2-install)
- [3. Behind a reverse proxy](#3-behind-a-reverse-proxy)
- [4. Media server scans](#4-media-server-scans)
- [5. Start and sign in](#5-start-and-sign-in)
- [6. Check that it works](#6-check-that-it-works)
- [Operating](#operating)
- [Updating](#updating)
- [Moving to another host, or retiring one](#moving-to-another-host-or-retiring-one)
- [Keeping nothing](#keeping-nothing)
- [Troubleshooting](#troubleshooting)

## Before you start

### What the host needs

- Linux on x86-64. ARM (a Raspberry Pi, for one) is not supported:
  wrapper-lite exists for x86-64 only ([FAQ](FAQ.md#does-calavera-run-on-a-raspberry-pi-or-another-arm-machine)).
  Developed and in daily use on Debian 12.
- Docker Engine with the Compose plugin (`docker compose version` works).
  Rootless Docker, Podman and SELinux hosts are untested.
- About 1.5 GB for the images, a few GB of staging space, and outbound
  HTTPS to Apple and GitHub. Building the `wrapper` image downloads about
  1 GB and takes several minutes.

### Values to collect first

| Value | Example | Goes into |
|---|---|---|
| Optional: address the UI is published on (default: all of the host's) | `192.168.1.20` or `127.0.0.1` | `BIND_ADDRESS` |
| Port | `8080` | `WEB_PORT` |
| Host names it is opened by (reverse proxy, local DNS) | `calavera.home.example` | `ALLOWED_HOSTS` |
| Optional: path of the music library **on the host** | `/mnt/music` | `LIBRARY_PATH` |
| Numeric user and group that own the files Calavera writes (with a library: the library's owner) | `1000` / `1000` | `PUID` / `PGID` |
| Timezone | `Europe/Berlin` | `TZ` |
| Optional, with a library: media server URL, user, password | `https://music.home.example`, `calavera` | typed into *Settings → Media server*, or `SUBSONIC_*` |
| The Apple ID that signs in | – | typed into the UI, never into a file |

### Rules that hold for every install

- **One Calavera per Apple ID, and one per library.** Stop the old instance
  before starting a new one that uses the same Apple ID or writes to the
  same library (see [Moving](#moving-to-another-host-or-retiring-one)).
- **Calavera asks for a password**, chosen on first start
  ([Start and sign in](#5-start-and-sign-in)). Until it is chosen, anyone who
  can reach the UI sees only the setup page, which needs the setup code from
  the server's log. It is a household login over plain HTTP, not a front
  door for the internet: keep the UI on your own network, or behind a reverse
  proxy with HTTPS.
- **Calavera never overwrites, renames or deletes anything in the library**
  ([library rules](USAGE.md#library-rules)). Nothing else in this guide
  writes there either: none of the steps below needs write access to the
  library from outside the container.

### Notes for automated agents

You can do every step here on your own except two, which need the person
who owns the install:

- **Signing in to Apple** needs their Apple ID password and a two-factor
  code from their device. Hand them the URL of the Account page.
- **Secrets** (the media server's password) come from them. They can type
  it into *Settings → Media server* themselves; if it goes into `.env`
  (`SUBSONIC_PASSWORD`), keep that file at mode `600`. Never put it into a
  commit, an issue or a log.

Do not run `docker compose down -v` on an instance that works (it deletes the
Apple session), do not write to the library path yourself, and ask before
stopping an instance that has a job running.

## 1. Prepare the host

### The music library

Optional. Without one, Calavera downloads to your device (the browser saves
each download as soon as it is ready); skip to [Staging](#staging). With
one, finished albums are filed under `<LIBRARY_PATH>/<Artist>/<Album>/`, and
`.env` needs two lines:

```bash
LIBRARY_PATH=/mnt/music
COMPOSE_FILE=compose.yaml:compose.library.yaml
```

`compose.library.yaml` mounts the library into the container. `LIBRARY_PATH`
without it stops the app at start, with a message saying so, rather than
letting it run without the library.

`LIBRARY_PATH` must exist, contain at least one entry and be writable by
`PUID:PGID`. Calavera refuses to write to an empty folder, because an empty
folder usually means a network share that is not mounted.

**On a network share** (NFS, SMB), the share must be mounted by the host
before Docker starts, and come back by itself after a reboot. With NFS, for
example, an `/etc/fstab` line like:

```
nas.home.example:/export/music  /mnt/music  nfs4  _netdev,nofail,x-systemd.automount  0 0
```

`x-systemd.automount` mounts it on first access, so it is there even if the
NAS comes up after the host. The container sees a mount that appears later
as well (the bind uses `rslave` propagation).

**File ownership.** With NFS (`sec=sys`) the NAS checks the numeric user ID,
not the name. Set `PUID`/`PGID` to the numbers that own the library on the
share, which can differ from your login on the new host:

```bash
stat -c '%u:%g %A' /mnt/music          # e.g. 1000:1000 drwxrwx---
```

Check that this user can write there (the `.calavera-check` file is
removed again at once):

```bash
sudo setpriv --reuid=1000 --regid=1000 --clear-groups \
  sh -c 'touch /mnt/music/.calavera-check && rm /mnt/music/.calavera-check && echo writable'
```

If this fails while the numbers match, the share maps users (NFS
`root_squash` does not matter here, `all_squash` does) or is exported
read-only.

**While importing**, Calavera writes into a hidden folder at the library's
root, `.calavera-incoming`, and moves the finished album into place from
there; the folder is gone again after each import. It needs to be on the
same file system as the rest of the library, which it is unless the library
is assembled from several disks (mergerfs and the like). Calavera notices
that and then copies next to the album instead.

### Staging

`STAGING_PATH` holds one download at a time and is emptied after each
import. It must be a folder of its own, never the library itself (Calavera
refuses to write to the library if it is). Keep it on a local disk, not on the library's share: the import
copies from staging to the library and reads every file back, which is
twice the network traffic if both are on the NAS. The default, the
`staging` Docker volume, is fine.

How much it needs depends on the quality: roughly, per hour of music,

| Quality | Per hour | An album of 45 minutes |
|---|---|---|
| 16-bit / 44.1 kHz (CD) | 0.5 GB | 0.4 GB |
| 24-bit / 96 kHz (the default cap) | 1.4 GB | 1.1 GB |
| 24-bit / 192 kHz | 2.2 GB | 1.6 GB |

A single song takes 20 to 150 MB. A few GB of free space is comfortable;
less works too, for smaller downloads.

**Before each download, Calavera estimates its size** from the songs'
lengths and the quality Apple offers (generously: loud masters compress
poorly) and checks it against the free space. A job that would not fit
fails at once with the numbers, for example *"this album needs about
1.6 GB, 0.7 GB is free"*, and the queue goes on with the next job. The
library's free space is checked the same way. If staging and the library
are on the same disk, both count against it, as the import copies before
staging is emptied.

**What stays in staging:** downloads for a device until they are fetched or
expire (*Settings → Storage → Not yet downloaded to a device*), and the
files of downloads that were not imported (failed, interrupted, or the album
was already in the library) for *Keep N tracks* and *Add missing tracks*,
until they expire (*Settings → Storage → Failed or skipped downloads*, a
week by default). *Settings → Storage* shows how much that is and discards
it at once.

### The host clock

The clock must be right. Apple's servers reject a session that is used with
a wrong time, and once that happens it stays rejected: downloads fail until
someone signs in again. This has happened in practice, after a server
booted with its hardware clock years off; the time was corrected within
minutes, but the containers had already started.

Since 0.18.0 the wrapper guards against this itself: before it starts
wrapper-lite or a sign-in, it compares its clock with the `Date` of an
answer from `music.apple.com`. While they differ by more than a minute, or
Apple cannot be reached, it waits and checks again every 15 seconds. The
account shows *Waiting for clock*, and the wrapper's health check reports
it.

Optionally, make the whole host wait for the clock as well. This is a host
setting and affects all containers. On Debian and other systemd hosts with
`systemd-timesyncd`, make Docker wait for the first time synchronisation,
for at most three minutes:

```bash
sudo systemctl enable systemd-time-wait-sync.service
sudo mkdir -p /etc/systemd/system/systemd-time-wait-sync.service.d /etc/systemd/system/docker.service.d
printf '[Service]\nTimeoutStartSec=3min\n' | sudo tee /etc/systemd/system/systemd-time-wait-sync.service.d/timeout.conf
printf '[Unit]\nWants=time-sync.target\nAfter=time-sync.target\n' | sudo tee /etc/systemd/system/docker.service.d/wait-for-time-sync.conf
sudo systemctl daemon-reload
```

Docker by itself waits only for `time-set.target`, which is reached as soon
as the clock has *some* value, for example the time saved at the last
shutdown. `time-sync.target` waits until the time has actually been
synchronised over the network. Without the timeout, a host that cannot
reach a time server would never start Docker.

## 2. Install

Use the latest release tag from
[Releases](https://github.com/bhadid/calavera/releases) rather than `main`:

```bash
git clone --branch v0.21.5 https://github.com/bhadid/calavera.git
cd calavera
```

That is all that is required. Every setting is optional; without a `.env`,
Calavera runs on port 8080 of every address of the host, downloads to your
device, keeps its data in Docker volumes and asks for a password on first
start. To change a setting, `cp .env.example .env`, `chmod 600 .env`, and
uncomment what you need:

| Variable | Meaning |
|---|---|
| `BIND_ADDRESS` | Address the UI is published on: the host's LAN IP, or `127.0.0.1` behind a reverse proxy on this host. Default: every address. |
| `WEB_PORT` | Port of the UI. Default `8080`. |
| `ALLOWED_HOSTS` | Host names the UI is opened by, comma-separated: a local DNS name, or the reverse proxy's host name. Requests for any other name are refused (protection against DNS rebinding). IP addresses and `localhost` are always accepted. |
| `TRUSTED_PROXIES` | Optional: the IP address of your reverse proxy, or its network, comma-separated if there are several. Wrong passwords then count for each visitor instead of for everyone behind the proxy; see [Behind a reverse proxy](#3-behind-a-reverse-proxy). A mistake in it stops the app. |
| `APP_PASSWORD` | The login password, instead of choosing it in the UI. Needed with [Keeping nothing](#keeping-nothing), which forgets a chosen one at every restart. |
| `RESTRICTED_PASSWORD` | Optional: the password for [restricted access](USAGE.md#restricted-access), instead of setting it under *Account*. Must differ from the main one. Changing or removing it signs out whoever used it. |
| `LOGIN` | `off`: no login of Calavera's own, for an install behind a [login proxy](#a-login-in-front). |
| `LIBRARY_PATH` | Optional: the music library on the host. Must exist, must not be empty, and be writable by `PUID:PGID`. Empty: downloads go to your device. |
| `COMPOSE_FILE` | Which Compose files to use. `compose.yaml:compose.library.yaml` with a library; see [The music library](#the-music-library) and [Keeping nothing](#keeping-nothing). |
| `DATA_PATH` | Folder for the queue, history and settings (`calavera.db`) instead of the `data` Docker volume, e.g. `./data`. Must be writable by `PUID:PGID`. |
| `STAGING_PATH` | Folder for downloads in progress instead of the `staging` Docker volume, e.g. `./data/staging`; see [Staging](#staging). |
| `TZ` | Timezone, e.g. `Europe/Berlin`. Used for times in the logs. |
| `PUID` / `PGID` | Numeric owner of the files Calavera writes: in the library, and in `DATA_PATH`/`STAGING_PATH`. Default `1000`. |
| `SUBSONIC_URL` / `SUBSONIC_USER` / `SUBSONIC_PASSWORD` | Optional, with a library: the media server, instead of setting it up in the UI; see [Media server scans](#4-media-server-scans). |


Build the images:

```bash
docker compose build
```

To build each image straight from a tag in a compose file of your own
instead, use `build: https://github.com/bhadid/calavera.git#v0.21.5:app` (or
`…:wrapper`), and copy `security_opt`, `cap_drop`, `read_only`, `tmpfs`,
volumes and ports from `compose.yaml` (and `compose.library.yaml` for a
library): the wrapper does not start without its three relaxed options
(`compose.yaml` explains each). Each release's notes list the changes to the
compose files under **Compose changes**, so a copy can be kept in step.

The `.env` names are not the names inside the containers. What each one
becomes:

| `.env` | In the containers |
|---|---|
| `BIND_ADDRESS`, `WEB_PORT` | app: published as `BIND_ADDRESS:WEB_PORT:8080`; `BIND_ADDRESS` is also added to `CALAVERA_ALLOWED_HOSTS` |
| `ALLOWED_HOSTS` | app: `CALAVERA_ALLOWED_HOSTS` (comma-separated) |
| `TRUSTED_PROXIES` | app: `CALAVERA_TRUSTED_PROXIES` (comma-separated) |
| `RESTRICTED_PASSWORD` | app: `CALAVERA_RESTRICTED_PASSWORD` |
| `LOGIN` | app: `CALAVERA_LOGIN` (`on` or `off`) |
| `APP_PASSWORD` | app: `CALAVERA_PASSWORD` |
| `LIBRARY_PATH` | app: mounted at `/library` (`compose.library.yaml`), and `CALAVERA_LIBRARY_DIR=/library`. Both or neither: the variable without the mount stops the app. |
| `DATA_PATH` | app: mounted at `/data` |
| `STAGING_PATH` | app: mounted at `/staging` |
| `SUBSONIC_URL` / `_USER` / `_PASSWORD` | app: `CALAVERA_SUBSONIC_URL` / `_USER` / `_PASSWORD` |
| `PUID` / `PGID` | app: `user: PUID:PGID` |
| `TZ` | both: `TZ` |

Fixed in `compose.yaml`, to copy as they are: the app's
`CALAVERA_WRAPPER_URL=http://wrapper:12340`,
`CALAVERA_SUPERVISOR_URL=http://wrapper:12341` and
`CALAVERA_CONTROL_TOKEN_FILE=/control/token`; the `control` volume (the
wrapper at `/control`, the app at `/control:ro`); and the `wrapper-session`
volume at `/app/rootfs/data`. [Keeping nothing](#keeping-nothing) adds
`CALAVERA_IN_MEMORY=1`, `CALAVERA_STAGING_DIR=/ramdisk` and that RAM disk
(`compose.in-memory.yaml`).

## 3. Behind a reverse proxy

Calavera speaks plain HTTP; a reverse proxy in front of it can add HTTPS
and a host name. Three things matter:

1. **Put the proxy's host name into `ALLOWED_HOSTS`.** Otherwise every
   request is answered with *421: Calavera does not answer to the host
   name …*.
2. **Pass the original `Host` header on.** Calavera refuses a change
   (`POST`, `PUT`, `DELETE`) whose `Origin` names a different host than
   `Host` (*403: Cross-site request refused*). Caddy passes it on by
   default; with nginx set `proxy_set_header Host $host;`.
3. **Do not buffer responses.** The Queue page gets live updates over
   Server-Sent Events (`/api/events`), and downloads to the device can be
   large. Calavera sends `X-Accel-Buffering: no`, which nginx obeys; Caddy
   does not buffer these anyway.

Where the proxy runs decides `BIND_ADDRESS`:

| Proxy | `BIND_ADDRESS` | Proxy points at |
|---|---|---|
| On another machine | this host's LAN IP | `<LAN IP>:<WEB_PORT>` |
| On this host, installed directly | `127.0.0.1` | `127.0.0.1:<WEB_PORT>` |
| On this host, in a Docker container | this host's LAN IP, or a shared Docker network (below) | `<LAN IP>:<WEB_PORT>` or `calavera-app-1:8080` |

Caddy, for example:

```
calavera.home.example {
	reverse_proxy 192.168.1.20:8080
}
```

nginx:

```nginx
location / {
    proxy_pass http://192.168.1.20:8080;
    proxy_set_header Host $host;
    proxy_read_timeout 1h;
}
```

With the LAN IP bound, the UI stays reachable directly too. To allow only
the proxy, filter the port in the host's firewall. Docker's published ports
bypass `INPUT` rules, so the rule goes into the `DOCKER-USER` chain.

**Sharing a Docker network** with a proxy or media server in another
Compose project needs no change to `compose.yaml`. A
`compose.override.yaml` next to it is read automatically, and git ignores
it, so updates leave it alone. With `COMPOSE_FILE` set in `.env` (a
library, say), it is not read automatically: add it at the end,
`COMPOSE_FILE=compose.yaml:compose.library.yaml:compose.override.yaml`.

```yaml
services:
  app:
    networks: [default, proxy]
networks:
  proxy:
    external: true
    name: proxy          # the network the other project created
```

Set `BIND_ADDRESS` to `127.0.0.1` if nothing should reach the UI except
through that network.

**Whose wrong passwords count.** After five wrong passwords in five minutes
a visitor has to wait. Behind a proxy everyone has the proxy's address, so
they all wait together. To count each visitor alone, put the proxy's address
into `TRUSTED_PROXIES`:

- Not sure which address? After the first request through the proxy, the
  app's log names it (`docker compose logs app | grep TRUSTED_PROXIES`).
- Name only the proxy, never your whole LAN: whoever is listed can claim to
  be any address. If the log names the gateway of Calavera's Docker network
  (`172.x.0.1`), visitors who come without the proxy may have that address
  too; a shared Docker network (above) avoids this.
- The proxy must send `X-Forwarded-For`. Caddy does; for nginx see the
  example under [Restricted access only](#restricted-access-only).

### Restricted access only

With [restricted access](USAGE.md#restricted-access) set up, people can use
the same address as you, and the password decides what they get. To give them
an address of their own where full access does not exist, let the proxy add
the header `X-Calavera-Access` to that host name:

```
calavera.home.example {
	reverse_proxy 192.168.1.20:8080
}
music.home.example {
	reverse_proxy 192.168.1.20:8080 {
		header_up X-Calavera-Access restricted
	}
}
```

nginx, in the `server` block of that name:

```nginx
location / {
    proxy_pass http://192.168.1.20:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Calavera-Access restricted;
    proxy_read_timeout 1h;
}
```

Both names go into `ALLOWED_HOSTS`. On the second one the main password is a
wrong password, browsers signed in with full access are not signed in, and
the first password cannot be chosen. Thirty wrong passwords in five minutes,
from everyone there together, pause signing in on that name only; your own
sign-in is not affected.

**Check it** after setting it up, and after changes to the proxy:

```bash
curl -s https://music.home.example/api/health
```

must answer `{"status":"ok"}` without a version. With a version, the header
is missing and the name offers the normal sign-in.

What the header does not do:

- It limits the host name, not the network. Whoever can open port 8080
  directly, or the other name, still gets the normal sign-in page. To prevent
  that, filter the port as described above, and the other name in the proxy.
- The header only takes access away. Any value counts, and a visitor who
  sends it gains nothing. But someone who can open the port directly could
  use up the thirty attempts, and so pause new sign-ins on that name.
- With `LOGIN=off` the name answers nothing: restricted access needs
  Calavera's own login.

#### When the outer proxy is less trusted

The restricted name may be served by a proxy you trust less than your own: a
rented server, say, that reaches your home through a tunnel. Do not let that
proxy add the header, as a mistake there would open the normal sign-in. Give
the proxy at home a port of its own that always adds it, and let the tunnel
reach only that port:

```
visitor ── outer proxy ── tunnel ── home proxy :8082 ── Calavera :8080
                                    adds the header
```

Caddy at home, with `10.0.0.2` as the outer proxy's address in the tunnel:

```
{
	servers :8082 {
		trusted_proxies static 10.0.0.2
		trusted_proxies_strict
	}
}
http://:8082 {
	reverse_proxy 192.168.1.20:8080 {
		header_up X-Calavera-Access restricted
		header_up X-Forwarded-For {client_ip}
	}
}
```

- **Open only 8082 to the tunnel.** Not Calavera's port, and not the home
  proxy's other ports (usually 80 and 443) either: your own name is served
  there, with the normal sign-in.
- **Never type the main password on the restricted name.** Calavera refuses
  it, but the outer proxy can read it. It can read everything else sent
  there too, including the restricted password; what it can do with that
  ends at restricted access.
- `TRUSTED_PROXIES` gets the home proxy's address only, and `ALLOWED_HOSTS`
  the restricted name. The outer proxy must pass on the original `Host`.
- Keep `trusted_proxies` limited to that port, so that the outer proxy is not
  believed anywhere else.
- Without the `X-Forwarded-For` line, or if the tunnel changes the outer
  proxy's address, all visitors share one limit on wrong passwords, and
  Calavera's log does not mention it. To check, enter five wrong passwords
  on one device: another one, with a different public address, must still
  be able to sign in.

### A login in front

Calavera's own login is one household password. A proxy that asks for a
login of its own works in front of it as well: for example oauth2-proxy or
Authelia with an OpenID Connect provider such as Pocket ID (passkeys). It
was tested with Caddy, oauth2-proxy and Pocket ID. With such a proxy,
`LOGIN=off` in `.env` turns Calavera's own login off, so you sign in once.
(Everyone the proxy lets in then has full access: restricted access needs
Calavera's own login.)
What matters:

- **Nothing may reach Calavera past the proxy.** Set `BIND_ADDRESS` to
  `127.0.0.1` and let the proxy reach it over a shared Docker network
  (above), or filter the port as described above. Otherwise the login is
  one port number away.
- **Answer API requests with 401, and send only page loads to the sign-in
  page.** A page loads several things at once (icons, API calls, the event
  stream). If each of them is redirected, each starts a sign-in of its own,
  and they overwrite each other: the sign-in then fails (with
  oauth2-proxy: *PKCE code challenge did not match*). Browsers mark page
  loads with `Sec-Fetch-Mode: navigate`. When an API request gets a 401, or
  a redirect, Calavera shows *You were signed out* with a button to reload.
- **Pass on the proxy's `Set-Cookie` with the 401**, so an ended session's
  cookie is deleted in the browser instead of being sent again and again.

With Caddy and oauth2-proxy (`--reverse-proxy`, `--upstream=static://202`,
`--whitelist-domain=calavera.home.example`, `--cookie-csrf-per-request`):

```
calavera.home.example {
	handle /oauth2/* {
		reverse_proxy oauth2-proxy:4180 {
			header_up X-Real-IP {remote_host}
			header_up X-Forwarded-Uri {uri}
		}
	}
	handle {
		forward_auth oauth2-proxy:4180 {
			uri /oauth2/auth
			header_up X-Real-IP {remote_host}
			@error status 401
			handle_response @error {
				copy_response_headers {
					include Set-Cookie
				}
				@page header Sec-Fetch-Mode navigate
				handle @page {
					redir * /oauth2/sign_in?rd={scheme}://{host}{uri}
				}
				handle {
					respond 401
				}
			}
		}
		reverse_proxy app:8080
	}
}
```

What the test showed about oauth2-proxy with Pocket ID:

- **Signing out** at `/oauth2/sign_out` alone signs you straight back in,
  as the provider still knows you. Send it on to the provider's sign-out:
  `/oauth2/sign_out?rd=https%3A%2F%2Fid.home.example%2Fapi%2Foidc%2Fend-session`
  (and add `--whitelist-domain=id.home.example`). Pocket ID asks to confirm
  there; until that click its session, and so the way back in, stays.
- **Taking access away** takes effect at the next session refresh
  (`--cookie-refresh`, for example `5m`) when the user is disabled or signs
  out at Pocket ID. Removing the user from the allowed group takes up to the
  token's lifetime (an hour): Pocket ID then refuses the refresh with
  `access_denied`, which oauth2-proxy treats as temporary. Disable the user
  to cut access quickly.
- Pocket ID marks addresses that an admin entered as unverified, which
  oauth2-proxy refuses by default. When access is decided by a group, not
  by the email address, `--insecure-oidc-allow-unverified-email` is safe.

## 4. Media server scans

With a library only. A media server on another machine does not notice new files on a network
share. With a server that speaks the Subsonic API (Navidrome, gonic and
others) set up, Calavera asks it to scan after each import. Set it up under
*Settings → Media server → Set up…*: its address, a user and its password.
Calavera tests the connection and saves it only if it works.

Or set `SUBSONIC_URL`, `SUBSONIC_USER` and `SUBSONIC_PASSWORD` in `.env`
and run `docker compose up -d`, for an install that is set up without the
UI. Values in `.env` win: the UI then shows the server but cannot change
it. Remove the three lines to set it up in the UI instead.

The address is any that the `app` container can reach:

- **The media server's normal URL**, e.g. through your reverse proxy
  (`https://music.home.example`). This is the simplest choice. With
  `https`, the certificate must be from a public certificate authority
  (Let's Encrypt and the like): the container trusts only those, not a
  private CA such as Caddy's `tls internal`.
- **Its LAN address and port**, e.g. `http://192.168.1.20:4533`.
- **Its container name on a shared Docker network**, e.g.
  `http://navidrome:4533`, with the network added as shown
  [above](#3-behind-a-reverse-proxy). Plain HTTP is fine here, as the
  traffic never leaves the host.

The user must be allowed to start scans (in Navidrome: an admin); a
separate user just for Calavera is a good idea. Subsonic's sign-in needs
the password itself, so Calavera keeps it as it is: in `calavera.db` (the
`data` volume) when set up in the UI, otherwise in `.env`. The UI takes the
password but never shows it again. To the media server it is sent only as
Subsonic's salted token, which can still be replayed by anyone who reads
the traffic, so use `https` across a network you do not trust. A media server that
cannot be reached never fails a job. [Using Calavera](USAGE.md#media-server-scans)
describes how it behaves in use.

## 5. Start and sign in

```bash
docker compose up -d
docker compose ps        # app: "healthy" after about 15 seconds, wrapper after about a minute
```

Open `http://<host>:8080` (or the proxy's URL). The first time, Calavera
asks you to choose its password, with a setup code that shows you have
access to the server:

```bash
docker compose logs app | grep "setup code"
```

The code is new at every start until a password is chosen. A sign-in lasts
30 days from its last use. Under *Account → Calavera*, *Change…* changes
the password (which signs out every other browser) and *Sign out* signs out
this browser. Forgot it:

```bash
docker compose exec app python -m calavera reset-password
```

Then go to **Account** in the menu and sign in with the Apple ID
and password; a field for the two-factor code appears if Apple asks for one.
The password is not stored. On a network you do not trust, sign in from the
terminal instead:

```bash
docker compose exec wrapper python3 /app/supervisor.py login
```

More in [Using Calavera](USAGE.md#signing-in).

## 6. Check that it works

Work through these in order; each one rules out a different part.

1. **Containers:** `docker compose ps` shows both running and `app` as
   `healthy`.
2. **Status:** in the UI, the pill reads *Signed in*, and the Queue page
   shows no problem notice. Or, from the host, signed in with curl:

   ```bash
   curl -s -c cookies -H 'Content-Type: application/json' \
     -d '{"password": "<password>"}' http://<host>:8080/api/auth/login
   curl -s -b cookies http://<host>:8080/api/status | python3 -m json.tool
   rm cookies
   ```

   Expect `wrapper.ready: true`, `wrapper.auth.ok: true` and, with a
   library, `library.ok: true` (without one, `library: null`).
3. **Proxy:** open the UI by its proxy URL, and on *Settings* change any
   setting and change it back. That is a change request through the
   proxy; a 403 or 421 points to [the proxy rules](#3-behind-a-reverse-proxy).
4. **Media server**, if set up: *Settings → Media server → Test connection*.
5. **Downloading, without touching the library:** open any album, choose one
   song, and press the **download arrow** (to this device, not *Add to
   library*). The job runs through the Queue, and when it is ready the
   browser saves the file by itself. That proves the Apple session, the decryption keys and the
   FLAC conversion. Remove the job afterwards.
6. **The library**, if there is one: add one song or single you want anyway with *Add to
   library*. It should end as *In library*, and appear under
   `<LIBRARY_PATH>/<Artist>/<Album>/` with the owner `PUID:PGID`, and in the
   media server after its scan.

## Operating

```bash
docker compose ps
docker compose logs -f app        # or: wrapper
docker compose stop               # keep everything, stop running
docker compose down               # remove containers; session, queue and settings are kept
```

| What | Where | Kept by |
|---|---|---|
| Apple session | `wrapper-session` Docker volume | restarts, rebuilds, `down`; **not** `down -v` |
| Queue, history, settings, the login | `data` Docker volume (or `DATA_PATH`) | restarts, rebuilds, `down`; **not** `down -v` |
| Downloads in progress | `staging` Docker volume (or `STAGING_PATH`) | emptied after each import; kept files expire (see [Staging](#staging)) |

Both containers restart by themselves after a reboot (`restart:
unless-stopped`). A download running during a restart becomes
*Interrupted*; *Retry* runs it again.

## Updating

New versions are listed under
[Releases](https://github.com/bhadid/calavera/releases), each with notes on
what changed and anything to do when upgrading. Look at the Queue first: a
running download is interrupted by the restart. Then, in the cloned folder:

```bash
docker tag calavera-app:local calavera-app:rollback        # for going back
docker tag calavera-wrapper:local calavera-wrapper:rollback
git fetch --tags
git checkout vX.Y.Z          # the release you are updating to
docker compose build
docker compose up -d
```

**Version numbers:** from 0.21.0 on, a patch version (the last number) needs
nothing but these commands. Whatever changes the Compose files or the
database, or needs a step by hand, gets a new minor version (0.22.0, not
0.21.1). If you update automatically, stay with patch versions, and skip the
update while a download is running.

`.env`, `compose.override.yaml`, the Apple session, the queue, history and
settings are kept. Then run checks 2 and 5 from
[Check that it works](#6-check-that-it-works).

**Going back:** `git checkout` the previous tag, then
`docker tag calavera-app:rollback calavera-app:local` (and the same for
`wrapper`) and `docker compose up -d`. Or simply build the previous tag
again.

### Upgrading to 0.21.0

Nothing to do. New, and only if you want it:

- A host name with [restricted access only](#restricted-access-only), by one
  line in your reverse proxy.
- `TRUSTED_PROXIES`, so that wrong passwords [count for each
  visitor](#3-behind-a-reverse-proxy) behind a proxy. With a compose file of
  your own, add `CALAVERA_TRUSTED_PROXIES: ${TRUSTED_PROXIES:-}` to the app's
  environment to use it.

Browsers with restricted access are asked once for a name, also those that
are signed in already.

**Going back to 0.20.3:** it does not know the header, so the main password
works on the restricted host name again. Take that name out of the proxy
first.

### Upgrading to 0.20.3

Nothing to do.

### Upgrading to 0.20.2

Nothing to do.

### Upgrading to 0.20.1

Nothing to do.

### Upgrading to 0.20.0

Nothing to do. New and off until you set it: [restricted
access](USAGE.md#restricted-access), a second password for people in your
household. With a compose file of your own, add
`CALAVERA_RESTRICTED_PASSWORD: ${RESTRICTED_PASSWORD:-}` to the app's
environment if you want to set it in `.env`; under *Account* it works
without. `GET /api/status` no longer has the wrapper's log
(`wrapper.log_tail`); it is at `GET /api/account/log`.

Going back to 0.19.0 works, but it does not know restricted access: whoever
used it is signed out, and its password opens nothing.

### Upgrading to 0.19.0

Every browser has to sign in once more; the password stays. Nothing else to
do. New: *Account → Signed-in browsers* lists them and can sign them out.
To be able to go back, copy `calavera.db` first, with the app stopped
([what is kept where](#operating) says where it is); 0.18.1 also starts
with the upgraded file, and asks to sign in again.

### Upgrading to 0.18.1

Nothing to do.

### Upgrading to 0.18.0

Nothing to do; `docker compose up -d` picks up the new health check. The
wrapper now waits for a right clock before it starts (see [The host
clock](#the-host-clock)): the host setting described there is optional
from now on. With a compose file of your own, add the wrapper's
`healthcheck` from `compose.yaml`.

### Upgrading to 0.17.1

Nothing to do.

### Upgrading to 0.17.0

Nothing to do. The accent colour is now kept on the server, for every
browser and the sign-in page. A colour chosen before is not carried over:
choose it again under *Settings → Appearance*.

### Upgrading to 0.16.3

Nothing to do: `docker compose build` then `docker compose up -d`. A phone
that saved Calavera to its home screen keeps the old icon until it is
added again.

### Upgrading to 0.16.2

Nothing to do: `docker compose build` then `docker compose up -d`. The
wrapper's log no longer shows the content keys 0.16.1 logged; to clear
those from the log as well, the wrapper container has to be recreated
(`docker compose up -d --force-recreate wrapper`), which keeps the Apple
session.

### Upgrading to 0.16.1

Nothing to do, but the wrapper is rebuilt, which takes several minutes:
`docker compose build` then `docker compose up -d`. The Apple session is
kept.

### Upgrading to 0.16.0

Nothing to do. Your Calavera can now have a name of its own, under
*Settings → Appearance*.

### Upgrading to 0.15.0

Nothing to do. The media server can now be set up under *Settings → Media
server*. A media server in `.env` keeps working as before; to manage it in
the UI instead, remove the three `SUBSONIC_*` lines, run
`docker compose up -d`, and set it up there.

### Upgrading to 0.14.0

Calavera now has a login, and new installs keep their data in Docker
volumes. Before `docker compose up -d`, add to `.env`:

```bash
DATA_PATH=./data
```

Otherwise Calavera starts with an empty queue and default settings (the old
ones stay in `data/`: add the line and `docker compose up -d` again). Then
open the UI and choose the password with the setup code from
`docker compose logs app`, or set `APP_PASSWORD`. Behind a login proxy of
your own, `LOGIN=off` keeps things as they were. `BIND_ADDRESS` is now
optional (default: every address); keep yours.

### Upgrading to 0.13.0 with a library

The library is optional since 0.13.0, and `compose.yaml` no longer mounts
it: add this line to `.env` before `docker compose up -d`:

```bash
COMPOSE_FILE=compose.yaml:compose.library.yaml
```

Without it the app does not start, and `docker compose logs app` says so.
If you have a `compose.override.yaml`, add `:compose.override.yaml` at the
end of that line, as `COMPOSE_FILE` turns off reading it automatically. An
install of the former kiosk edition (`compose.kiosk.yaml`) uses
`COMPOSE_FILE=compose.yaml:compose.in-memory.yaml` instead and leaves
`LIBRARY_PATH` empty; plain `docker compose` commands then work for it too.

### Upgrading from 0.5.0 or older

Since 0.6.0 the wrapper runs as user `10001` instead of root. The files that
older versions left in its two volumes belong to root, so once, after
`docker compose build`:

```bash
docker compose stop wrapper
docker compose run --rm --no-deps --user 0 --cap-add CHOWN --entrypoint chown wrapper -R 10001:10001 /app/rootfs/data /control
docker compose up -d
```

The Apple session is kept. Without this step the wrapper does not start, and
the Account page shows this command.

### The pinned components

Versions are pinned in the two Dockerfiles, so an image built from a tag
always gets the same components:

| Component | Pin | Where |
|---|---|---|
| wrapper-lite | commit `c2d7f4eb7d658b2f8042a5c69a758e1e66260c20` | `wrapper/Dockerfile` → `ARG WRAPPER_REF` |
| amdl | release `v0.1.4` + SHA-256 of the binary | `app/Dockerfile` → `ARG AMDL_VERSION`, `ARG AMDL_SHA256` |
| ffmpeg | static 7.1, image digest | `app/Dockerfile` |
| Python packages | direct ones in `requirements.in`, full lock generated | `app/backend/requirements.txt` |
| JavaScript packages | lockfile | `app/frontend/package-lock.json` |

To change one yourself, edit the pin, then `docker compose build && docker
compose up -d`, and run check 5. Calavera reads amdl's terminal output (see
`app/backend/calavera/amdl.py`), so after changing amdl download one whole
album and look at the result. There is no need to follow every upstream
release: update when something stops working or when you want a new
feature.

### Finding out about updates

In a copy kept on GitHub (a fork, for example), two things watch for
updates:

- **`.github/workflows/upstream-check.yml`** runs every Monday and compares
  the amdl and wrapper-lite pins with upstream. If either is behind, it
  opens an issue (label `upstream`) with the new version, the changes and
  the exact lines to put into the Dockerfile, including amdl's checksum. It
  never changes anything itself. Run it by hand under *Actions → Upstream
  check → Run workflow*, or locally with
  `DRY_RUN=1 .github/scripts/check-upstream.sh` (needs `curl` and `jq`).
- **Dependabot** (`.github/dependabot.yml`) opens weekly pull requests for
  Calavera's own dependencies, including the base images (pinned by tag and
  digest) and the GitHub Actions (pinned by commit). The ffmpeg image digest
  is not updated by it.

## Moving to another host, or retiring one

A new install starts empty: no queue, no history, default settings, and a
new Apple sign-in. The library is not part of an install, so a new host can
use the same library as before.

**Retiring the old instance**, in its cloned folder:

1. On the Queue page, wait until nothing is queued or running (or cancel
   it). Check that nothing is waiting under *Ready to download* or
   *Keep N tracks* that you still want.
2. Stop it and remove its containers, volumes and images:

   ```bash
   docker compose down -v --rmi all
   ```

   `-v` deletes the Apple session, so the old host cannot be started by
   accident with the same Apple ID later. Images tagged `:rollback` by an
   update are not removed by this; `docker image rm` them as well.
3. Delete the cloned folder (it holds `.env`, and `data/` if you set
   `DATA_PATH`; nothing in it is part of the library), and the `data` and
   `staging` volumes: `docker volume rm calavera_data calavera_staging`. Remove the old host's
   entry from the reverse proxy if it is no longer used.

Do this before signing in on the new host.

**Keeping the queue history and settings** instead of starting empty: after
step 1, `docker compose stop`, take `calavera.db` from its `DATA_PATH` (or
`docker compose cp app:/data/calavera.db .`), and put it into the new
install's data before its first start: its `DATA_PATH`, owned by its
`PUID:PGID`, or `docker compose create app && docker compose cp calavera.db app:/data/`.
Do not copy the `wrapper-session` volume; sign in again on the new host.

## Keeping nothing

Calavera without a library still keeps its queue, job logs, settings and
login in its data, and downloads in staging until they are fetched or
expire. To keep nothing instead, where the server should hold as little as
possible:

```bash
COMPOSE_FILE=compose.yaml:compose.in-memory.yaml    # in .env, LIBRARY_PATH empty
APP_PASSWORD=...                                    # or choose one after every restart
```

What it keeps, and where:

| | Default | `compose.in-memory.yaml` |
|---|---|---|
| queue, job logs, settings, the login | `data` volume | memory; gone after a restart |
| downloads in progress, ready ones | `STAGING_PATH` | a RAM disk (4 GB); gone after a restart |
| the Apple Music session | `wrapper-session` volume | the same (see below) |

A download is saved by the browser that asked for it, as soon as it is ready
(see [Downloading to your device](USAGE.md#downloading-to-your-device)); the Queue is only needed
for one that browser did not get. Settings are back to their defaults after
a restart. "Delete after download" removes a download from the RAM disk 10
minutes after your device got it.

Switching between the two keeps the Apple session, and the data is left
alone, so switching back brings the queue and settings back.

Limits:

- One album at a time must fit on the RAM disk while it is converted: about
  2 GB for an hour of hi-res audio. For bigger downloads raise both the
  `size` of `/ramdisk` and `mem_limit` (the RAM disk counts against it).
- A restart (an update, a reboot) ends a running download and empties the
  queue.

**The Apple session in RAM too.** By default the session stays on its
volume, so you do not sign in again after every restart. To keep it in RAM
as well, uncomment the `wrapper` lines at the end of
`compose.in-memory.yaml` (Docker Compose 2.24 or newer). Every restart of the wrapper then
asks for a new sign-in (with a two-factor code). This switch was not tested
with a sign-in yet.

## Troubleshooting

| Symptom | Look at |
|---|---|
| No setup code in `docker compose logs app` | A password is already set: sign in, or reset it with `docker compose exec app python -m calavera reset-password`. With `APP_PASSWORD` set there is no setup. |
| *Too many attempts* | Five wrong passwords or setup codes in five minutes; wait, then try again. Behind a reverse proxy, all browsers share this limit until its address is in [`TRUSTED_PROXIES`](#3-behind-a-reverse-proxy). Browsers already signed in are not affected. |
| *Calavera cannot start: TRUSTED_PROXIES …* | The setting takes IP addresses and networks only, such as `192.168.1.5` or `172.20.0.0/16`; no names, and not `*`. |
| After an upgrade to 0.14.0 the queue is empty | `DATA_PATH=./data` is missing in `.env`; see [Upgrading to 0.14.0](#upgrading-to-0140). |
| A page says *Calavera does not answer to the host name …* (421) | Add that name to `ALLOWED_HOSTS` in `.env`, then `docker compose up -d`. |
| *Cross-site request refused* (403) on every change | The reverse proxy changes the `Host` header; pass the original on. |
| Queue shows no live progress behind a proxy | The proxy buffers `/api/events`; turn buffering off for it. |
| Behind a login proxy, signing in fails or loops (oauth2-proxy: *PKCE code challenge did not match*) | The proxy redirects every request to the sign-in, not only page loads; see [a login in front](#a-login-in-front). |
| "Waiting for clock" | The server's clock differs from Apple's by more than a minute, or Apple cannot be reached: `docker compose logs wrapper` says which. The wrapper starts by itself once the clock is right; check the host's time synchronisation (`timedatectl`). See [The host clock](#the-host-clock). |
| "Wrapper offline" | `docker compose logs wrapper`. `unshare` or `mount ... failed` means the `security_opt` entries in `compose.yaml` are not in effect. |
| "Wrapper needs a fix" | Volumes from 0.5.0 or older still belong to root; see [Upgrading from 0.5.0 or older](#upgrading-from-050-or-older). |
| Jobs fail with "Not signed in" | The Account page, and the wrapper log at the bottom of it. |
| "Session expired" | Apple stopped accepting the session: `using cached MUSIC_TOKEN` or `Invalid CKC error` in `docker compose logs wrapper`. (`createMusicToken failed` alone is harmless: the second try worked.) Sign in again. A host that started with a wrong clock can cause it; see [The host clock](#the-host-clock). |
| *Apple refused the sign-in: … disabled* or *locked* | Apple locked the account. Unlock it at <https://iforgot.apple.com>, then sign in again. |
| "The library folder is empty" | The share is not mounted on the host, or `LIBRARY_PATH` is wrong. `ls <LIBRARY_PATH>` on the host. |
| "The library folder is not writable" | `PUID`/`PGID` do not match the owner on the share, or the share is exported read-only; see [The music library](#the-music-library). |
| Media server test fails with a certificate error | The media server's certificate is from a private CA; use its `http://` LAN or container address instead. |
| Search fails, downloads work | Apple changed its web player; `app/backend/calavera/catalog.py` needs an update. |
| A job fails with "N of M tracks downloaded" | The message gives amdl's reason; the job log has the rest. A refused `/key` means the session expired. |
| *Not enough space in the staging folder* / *in the library* | The message gives the numbers. Discard kept files under *Settings → Storage*, free space on the disk, or set `STAGING_PATH` to a bigger disk; then *Retry*. |
| *The staging folder is full* during a download | Something else filled the disk meanwhile. Tracks that finished are kept: free up space, then *Keep N tracks* or *Retry*. |
| A folder `.calavera-incoming` at the library's root, or Settings mentions an interrupted import | Calavera stopped (crash, power loss) during an import. The library is as it was; what is in that folder is an unfinished copy. Calavera never deletes it by itself, since it can no longer prove it made it: remove it by hand. |
| `lyrics http status=404` in the wrapper log | Harmless: Apple has no lyrics for that song, which is then saved without them. |
