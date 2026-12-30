# Calavera

[![CI](https://github.com/bhadid/calavera/actions/workflows/ci.yml/badge.svg)](https://github.com/bhadid/calavera/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/bhadid/calavera)](https://github.com/bhadid/calavera/releases/latest)
[![Licence](https://img.shields.io/github/license/bhadid/calavera)](LICENSE)

A small, self-hosted web UI that downloads albums and songs from Apple Music
as FLAC: into your own music library, or straight to your phone or laptop.

<img src="docs/screenshots/demo.gif" alt="A demo of Calavera in the dark appearance: searching for d-sturb, opening the album Through My Veins, whose page shows 9 of its 12 songs in the library, selecting all songs and unticking three, then pressing Download; the button's progress ring fills and Calavera reports Saving Through My Veins" width="720">

## What it does

- **Paste a link or search** the catalogue. Artist and album pages show
  what you already have.
- **Lossless, verified FLAC.** Each track is converted from Apple Lossless
  and checked to decode to identical audio. Hi-Res up to 24-bit / 192 kHz.
- **Your library, untouched.** Albums are filed under `Artist/Album/`;
  nothing existing is ever overwritten, renamed or deleted.
- **Or no library at all.** Your browser saves finished downloads by itself.
- **Pick songs** from an album, or add only the songs your copy is missing.
- **Lyrics, cover art and tags** embedded, with standard tag names.
- **New albums show up in Navidrome at once**, with optional scans through
  the Subsonic API.
- **Restricted access for the household:** an optional second password that
  allows search and downloads to the device, and keeps your library, settings
  and Apple account out of reach; if you like, on
  [a host name of its own](docs/DEPLOYMENT.md#restricted-access-only).
- **A queue that survives restarts**, with live progress and a log per job.
- Light and dark appearances, a phone layout, and each album in its cover's
  colours.

## Before you use it

- You need an Apple ID with an active Apple Music subscription. Calavera
  downloads only what that subscription lets you play.
- Calavera is not affiliated with or endorsed by Apple. Apple Music is a
  trademark of Apple Inc.
- Restricted access is for people in your own household. Everything it
  downloads runs through your Apple account, and passing music on to others
  is a different matter from using it yourself, legally too.
- Whether using this is permitted for you depends on Apple's terms and the
  law where you live. That is yours to check, and the use is at your own
  risk.
- The downloading and decryption are done by two separate projects,
  [amdl](https://github.com/zhaarey/apple-music-downloader) and
  [wrapper-lite](https://github.com/SyngUp/wrapper/tree/lite),
  which are fetched when you build the images. Nothing of theirs is in this
  repository, and no ready-made images are published.

## Quick start

You need Linux on x86-64 (not ARM; see the
[FAQ](docs/FAQ.md)) with Docker Engine and the Compose plugin, and about
1.5 GB for the images.

```bash
git clone --branch v0.21.6 https://github.com/bhadid/calavera.git
cd calavera
docker compose up -d --build
docker compose logs app | grep "setup code"
```

Open `http://<this host>:8080`, choose Calavera's password with the setup
code, then go to **Account** in the menu and sign in to Apple Music.

- Without further settings, downloads go to your device. **To use a music
  library**, set `LIBRARY_PATH` in `.env` and uncomment the `COMPOSE_FILE`
  line under it ([the music library](docs/DEPLOYMENT.md#the-music-library)).
- **Keep it on your own network.** The password guards a household install,
  over plain HTTP; for anything more, put a reverse proxy with HTTPS in
  front ([behind a reverse proxy](docs/DEPLOYMENT.md#3-behind-a-reverse-proxy)).
- Every setting is optional and lives in `.env` (see `.env.example`). To
  update, check out the new release tag and run
  `docker compose build && docker compose up -d`.

## Documentation

| | |
|---|---|
| [Using Calavera](docs/USAGE.md) | The pages, the queue, signing in, the library rules, media server scans |
| [Deployment](docs/DEPLOYMENT.md) | Every setting, network shares, reverse proxies, updating, moving, troubleshooting |
| [FAQ](docs/FAQ.md) | ARM and the Raspberry Pi, the wrapper's security options |
| [Architecture](docs/ARCHITECTURE.md) | The two containers, how a job runs, the security model |
| [Development](docs/DEVELOPMENT.md) | Building, tests, the API, conventions |
| [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) | Bug reports, pull requests, reporting security problems |

## Known limits

- Album and song links only. Playlists, artist "download everything", Dolby
  Atmos, AAC and music videos are not supported.
- One download at a time.
- An album counts as already there when its folder name matches, a track
  when its file name matches. Albums and tracks you named differently are
  not recognised ([library rules](docs/USAGE.md#library-rules)).
- No HTTPS of its own, and no user accounts: one household password, and an
  optional one for restricted access, over plain HTTP.
- Search uses an anonymous token taken from Apple's web player, the same way
  amdl does. If Apple changes the web player, search stops working until
  Calavera is updated; downloads by link keep working.
- The wrapper container needs seccomp, AppArmor and `/proc` masking relaxed;
  it is not privileged ([why](docs/FAQ.md#why-does-the-wrapper-container-need-relaxed-security-options)).
- Developed and in daily use on Debian 12 with Docker Engine. Other Linux
  distributions should work but are untested, as are rootless Docker,
  Podman and SELinux hosts.

## Credits

Calavera is a front end. The hard parts are done by
[amdl](https://github.com/zhaarey/apple-music-downloader) and
[wrapper-lite](https://github.com/SyngUp/wrapper), which Calavera
downloads at build time and does not redistribute.

## Licence

Copyright © 2026 bhadid.

Calavera is free software, licensed under the GNU Affero General Public
License, version 3 (`AGPL-3.0-only`). See [LICENSE](LICENSE).

In short: you may use, change and share it, but if you distribute a changed
version or let other people use one over a network, you must make your
source code available to them under the same licence. The Settings page links
to the source for that reason; if you run a modified copy for others, point
that link at your own source (`SOURCE_URL` in
`app/frontend/src/pages/Settings.tsx`).

The licence covers Calavera's own code. amdl, wrapper-lite and ffmpeg are
separate programs under their own terms, fetched when the images are built.
