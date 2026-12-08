# Calavera

[![CI](https://github.com/bhadid/calavera/actions/workflows/ci.yml/badge.svg)](https://github.com/bhadid/calavera/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/bhadid/calavera)](https://github.com/bhadid/calavera/releases/latest)
[![Licence](https://img.shields.io/github/license/bhadid/calavera)](LICENSE)

A small, self-hosted web UI that downloads albums and songs from Apple Music
into your own music library as FLAC.

Paste a link or search the catalogue, and Calavera downloads the lossless
version, converts it to FLAC, checks that the FLAC is bit-identical to the
original, and files it under `Artist/Album/` in your library without ever
overwriting what is already there.

<p>
  <img src="docs/screenshots/search-dark.png" alt="Calavera's search page in the dark appearance, searching for D-Sturb: the top result Synchronised in its cover's colours with Add to library, beside a list of songs, each with an add button or a checkmark, an artist, and album tiles" width="560">
  <img src="docs/screenshots/album-light.png" alt="Calavera's album page on a phone in the light appearance: Through My Veins by D-Sturb, 9 of 12 songs in the library, with a download button and Add 3 songs to library" width="200">
</p>

## Before you use it

- You need an Apple ID with an active Apple Music subscription. Calavera
  downloads only what that subscription lets you play.
- Calavera is not affiliated with or endorsed by Apple. Apple Music is a
  trademark of Apple Inc.
- Whether using this is permitted for you depends on Apple's terms and the
  law where you live. That is yours to check, and the use is at your own
  risk.
- Calavera is a front end. The downloading and decryption are done by two
  separate projects, [amdl](https://github.com/zhaarey/apple-music-downloader)
  and [wrapper-lite](https://github.com/WorldObservationLog/wrapper/tree/lite),
  which are fetched when you build the images. Nothing of theirs is in this
  repository, and no ready-made images are published.

## What it does

- **Queue** album and song links, one at a time, with live progress and a
  per-job log. The queue survives restarts.
- **Search** the Apple Music catalogue, browse an artist's albums, and see
  which albums you already have. Artist and album names link to their pages
  everywhere, including the download history.
- **Add to your library or download to your device.** A finished album goes
  into your music library, or your browser saves it by itself as soon as it
  is ready: one song as its file, more as a ZIP. No trip to the queue.
- **Choose songs.** Open an album to pick individual songs. Songs Apple lists
  but does not offer (greyed out in its own apps) are shown as such and left
  out automatically.
- **FLAC by default.** Each track is converted from Apple Lossless and
  verified to decode to identical audio before the original is deleted. Can be
  switched off to keep Apple Lossless (`.m4a`).
- **Hi-Res** up to 24-bit / 192 kHz, with a cap you set (96 kHz unless
  changed). An album's page says which quality Apple offers it in.
- **Synced lyrics, cover art and tags** embedded, using standard FLAC tag
  names.
- **Careful with your library.** Nothing existing is overwritten, renamed or
  deleted; an album whose folder already exists is skipped.
- **New albums show up in Navidrome at once.** Optional: after each import
  Calavera asks your media server (Subsonic API) to scan the library.
- **Sign in from the UI**, with two-factor code. The password is not stored.
- An interface of tiles after Apple's design guidelines, with light and dark
  appearances, a phone layout, the albums' own cover colours, and an optional
  accent colour.
- **Considerate towards Apple's servers.** A page costs one or two catalogue
  requests, pages you return to are remembered for a while instead of asked
  for again, and if Apple asks for a pause, Calavera keeps it.

## How it works

Two containers:

| Container | Contents | Network |
|---|---|---|
| `wrapper` | [wrapper-lite](https://github.com/WorldObservationLog/wrapper/tree/lite), which holds the Apple Music session and does the decryption, plus a small supervisor that runs the sign-in | Its own Compose network, shared with the app only |
| `app` | Calavera (API, queue, web UI), the [amdl](https://github.com/zhaarey/apple-music-downloader) downloader and ffmpeg | The web UI port |

A job runs through: download (amdl) → verify → convert to FLAC → import into
the library. More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Neither container runs as root: `app` runs as `PUID:PGID`, `wrapper` as user
`10001`, both without Linux capabilities.

## Install

You need Linux on x86-64 (not ARM, so no Raspberry Pi; see the
[FAQ](docs/FAQ.md)) with Docker Engine and the Compose plugin, and
about 1.5 GB for the images.

```bash
git clone --branch v0.14.0 https://github.com/bhadid/calavera.git
cd calavera
docker compose up -d --build
docker compose logs app | grep "setup code"
```

Open `http://<this host>:8080`, choose Calavera's password with the setup
code, then go to **Account** in the menu and sign in to Apple Music. Every setting is optional and lives in `.env`
(see `.env.example`).

**Keep it on your own network.** The password guards a household install,
over plain HTTP; for anything more, put a reverse proxy with HTTPS in front
([behind a reverse proxy](docs/DEPLOYMENT.md#3-behind-a-reverse-proxy)).

**With a music library**, set `LIBRARY_PATH` in `.env` and uncomment the
`COMPOSE_FILE` line under it; finished albums then go into your library
instead of to your device ([the music library](docs/DEPLOYMENT.md#the-music-library)).
To keep nothing at all on the server, see
[keeping nothing](docs/DEPLOYMENT.md#keeping-nothing).

**[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)** is the complete guide: every
`.env` setting, libraries on a network share, the host clock, reverse
proxies, media server scans, checking that it works, updating and rolling
back, moving to another host, and troubleshooting.

## Signing in

**Account → Sign in.** Enter the Apple ID and password; if Apple asks for
two-factor authentication a code field appears, with ten minutes to enter
the 6-digit code.

- The password goes from your browser to Calavera, on to the wrapper
  container, and is handed to wrapper-lite as a command-line argument (the
  only interface it offers). It is not written to disk, not logged, and not
  kept in memory after the sign-in process has started. It is visible in the
  wrapper container's process list while the sign-in runs.
- The UI is served over plain HTTP. On a network you do not trust, use the
  terminal instead:
  `docker compose exec wrapper python3 /app/supervisor.py login`
- What is kept is Apple's session, in the `wrapper-session` Docker volume. It
  survives restarts and rebuilds, but not `docker compose down -v`.
- Apple can end the session on its side, for example after the server ran
  with a wrong clock. The wrapper then keeps running, but Apple stops
  renewing its token and refuses decryption keys. Calavera notices both in
  the wrapper's log: the account shows *Session expired*, and the Account
  and Queue pages say since when. Signing in again fixes it.
- Apple IDs protected by hardware security keys cannot sign in: Apple issues
  no 6-digit codes for them.

## Using it

- **Search** (the start page): type an artist, album or song, or paste a
  link. Paste several links at once and *Add to library* queues them
  together. The **+** button on an album or song adds it to your library;
  a checkmark marks albums whose folder already exists. (The download
  arrow always means *to this device*: on an album page and in the queue.) Tap a cover or title to open the
  album, an artist's name to open the artist's page. It is laid out
  as in Apple's Music app: a row each for albums, singles and EPs, live
  albums, compilations and appearances; *See all* shows the whole group,
  loading more as you scroll. *All releases* lists everything newest
  first. Nothing Apple lists is left out: releases Apple's own grouping
  skips are mixed into their group with an *Other release* tag (tap it for
  why); their album pages carry the tag too.
- **Getting the latest from Apple:** pages you return to are remembered for
  a while (a search or an artist page for 15 minutes, an album for an hour)
  instead of asked for again. Reloading the page in your browser, or
  pressing *Search*, asks Apple afresh.
- **Downloading to your device:** press the download arrow and stay where
  you are: the button shows the progress, and when the files are ready the
  browser saves them. Keep Calavera open in that tab until then (a tab in
  the background or a phone that slept saves them when you come back).
  Chrome and Brave ask once whether Calavera may download several files.
  A download the browser held back can be saved with the **Save** button
  that the download button turns into, or from the Queue.
- **Queue:** what is downloading, with its progress, what is up next, what
  is ready to download to your device, and the history by day; tap an entry
  for its details, actions and log. A download for your device is deleted
  from the server 10 minutes after you downloaded it completely, and after a
  day if you never do (both in Settings). If the ZIP download breaks off,
  *Show single files* offers the songs one by one, and *Add to library* puts
  them into the library after all. An entry whose album is in your library
  downloads straight from there, without asking Apple again.
- **Album page:** year, label, quality and library state under the title,
  then every song with a checkmark. Everything not yet in your library
  starts selected; untick what you do not want. *Add to library* adds the
  ticked songs the library does not have; *Download* downloads every ticked
  song to this device, also ones the library has. Songs Apple does not offer
  cannot be ticked. Next to the buttons is the album's folder in the library. Calavera recognises an album
  only by that exact folder name (capitals aside), so an album you got
  elsewhere is found once its folder is renamed to match. Click the cover to
  see it large; right-click to save it as `Artist - Album.jpg`.
- **Settings:** highest sample rate, cover size, lyrics, FLAC on/off. Under
  *Store and language*, the store search looks in and the metadata
  language, chosen from what Apple offers. The language sets titles,
  genres and folder names of new downloads; many choose English for genres. Then
  free space on the library's and staging's disks and how long downloaded
  files are kept, and the media server. Under *Appearance*, light, dark or
  automatic, the accent colour (monochrome or one of eight colours), and
  whether the background moves. These choices are kept in your browser,
  not on the server.
- **Account:** the Apple sign-in.

Job outcomes:

| Status | Meaning |
|---|---|
| In library | Downloaded, verified, and copied to the library. A *partial* tag means some songs of the album are not available on Apple Music; the card says how many. |
| Already in library | The album folder exists; nothing was changed and usually nothing was downloaded. *Add missing tracks* adds the songs the folder lacks. |
| Failed | See the message and the log; the log keeps earlier runs of the job. A track that fails unexpectedly stops the import: nothing partial is imported on its own. If some tracks did finish, *Keep N tracks* imports those; otherwise retry, discard or remove the job. |
| Canceled / Interrupted | Stopped by you, or by a restart. *Retry* runs it again. |

### Library rules

Albums are stored as `<library>/<Artist>/<Album>/NN. Title.flac` plus
`cover.jpg`.

- Existing files and folders are never overwritten, renamed or deleted.
- An existing artist folder is reused (matched case-insensitively).
- An existing album folder means a whole-album download is skipped.
- Tracks are added to an existing album folder only when you ask for exactly
  that: by choosing songs, by downloading a single song, or with *Add missing
  tracks* / *Keep N tracks*. Only tracks that are not there yet are added. A
  track counts as present if a file with the same name exists in any audio
  format, so an album you hold as `.m4a` is not doubled up with `.flac`
  files. An existing cover image is kept.
- Nothing is added to a folder that holds a different edition of the album
  (explicit and clean under the same title, say). Calavera tells editions
  apart by the barcode in the files' tags, which it only reads; the album
  page then says *other edition in library*. Files without a barcode count
  as the same edition.
- Only verified tracks are imported. Songs Apple does not offer are left out
  up front and reported; any other failed track stops the import.
- If the library folder is missing, empty or read-only (for example an
  unmounted network share), nothing is written, and the add buttons are
  disabled with the reason; downloads to your device still work.
- The copy goes to a hidden folder at the library's root,
  `.calavera-incoming`, where every file is read back and checksummed. Only
  then is the album moved into place, in one step that never replaces
  anything. If anything fails, the library is as it was: Calavera removes
  what it put into that folder, and nothing else. It only ever deletes
  files it created there itself, checked by their identity on disk, one at
  a time and never a whole folder with its contents. The folder itself
  exists only during an import.

### Media server scans

A media server notices new files by watching the file system, which does
not work across a network share: Navidrome on another machine never hears
of an album Calavera writes to the share. With a Subsonic server set up
(Navidrome, gonic and others), Calavera asks it to scan after each import,
and the album shows up as soon as that scan is done (usually seconds). Set
`SUBSONIC_URL`, `SUBSONIC_USER` and `SUBSONIC_PASSWORD` in `.env`, run
`docker compose up -d`, and check it under *Settings → Media server → Test
connection*.

- The user must be allowed to start scans: in Navidrome, an admin. A
  separate user just for Calavera is a good idea.
- The password stays in `.env` (keep it `chmod 600`); the UI never shows or
  takes it. It is not sent in clear text either: Subsonic's token
  authentication sends a salted hash. That hash still lets anyone who can
  read the traffic use the account, so use `https://` across an untrusted
  network.
- The *Scan after each import* switch under *Settings → Media server*
  turns the automatic scans off and on; *Scan now* still works when it is
  off.
- Albums imported while a scan runs are covered by one more scan after it.
  The job's log says when the scan was asked for and when it finished; a
  media server that cannot be reached never fails a job.
- *Scan now* on the same page starts a scan by hand.

"Already exists" means *the same folder name*. `Album (Deluxe Edition)` and
`Album` are different albums, and so is an album you keep under another
naming scheme.

## Operating and updating

The Apple session, the queue, history and settings survive restarts and
rebuilds. To update, check out the new release tag, then
`docker compose build && docker compose up -d`. Each release's notes say if
anything else is needed. Details, including going back to a previous
version, are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#updating).

## Known limits

- Album and song links only. Playlists, artist "download everything", Dolby
  Atmos, AAC and music videos are not supported.
- One download at a time.
- A single song is stored in its album's folder. A later whole-album download
  is then reported as *Already in library*; use *Add missing tracks* to get
  the rest.
- Whether a track is "already there" is decided by file name (track number
  and title). Tracks you named differently are not recognised.
- No HTTPS of its own: one household password over plain HTTP (see
  [Install](#install)).
- Search uses an anonymous token taken from Apple's web player, the same way
  amdl does. If Apple changes the web player, search stops working until
  `app/backend/calavera/catalog.py` is updated; downloads by link keep working.
- wrapper-lite needs three relaxed Docker security options: seccomp and
  AppArmor unconfined, and an unmasked `/proc` (why, and what still
  protects the host: [FAQ](docs/FAQ.md#why-does-the-wrapper-container-need-relaxed-security-options)). It runs as an unprivileged user without capabilities,
  which keeps the host's kernel settings out of its reach; what remains is
  that it may create user namespaces and use system calls Docker would
  otherwise filter. It does not run privileged.
- Developed and in daily use on Debian 12 with Docker Engine. Other Linux
  distributions should work but are untested, as are rootless Docker,
  Podman and SELinux hosts. ARM, including the Raspberry Pi, is not
  supported: wrapper-lite is x86-64 only ([FAQ](docs/FAQ.md#does-calavera-run-on-a-raspberry-pi-or-another-arm-machine)).

## Development

Questions: [docs/FAQ.md](docs/FAQ.md). Development: see
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md). For bug reports and pull requests see
[CONTRIBUTING.md](CONTRIBUTING.md); for security problems,
[SECURITY.md](SECURITY.md).

## Credits

Calavera is a front end. The hard parts are done by
[amdl](https://github.com/zhaarey/apple-music-downloader) and
[wrapper-lite](https://github.com/WorldObservationLog/wrapper), which Calavera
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
