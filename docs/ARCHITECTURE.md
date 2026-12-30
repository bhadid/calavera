# Architecture

## Overview

```
 browser ──HTTP──▶ app container                          wrapper container
                   ┌───────────────────────────────┐      ┌──────────────────────────┐
                   │ FastAPI  (calavera.api)       │      │ supervisor.py   :12341   │
                   │   /api/*      JSON            │─────▶│   /health /login /2fa    │
                   │   /api/events Server-Sent     │      │   starts and restarts ▼  │
                   │   /*          built frontend  │      │ wrapper-lite    :12340   │
                   │ JobManager (calavera.jobs)    │      │   Apple session,         │
                   │   amdl ──────────────────────────────▶   decryption API        │
                   │   ffmpeg, mutagen             │      └──────────────────────────┘
                   └───────────────────────────────┘
                     │ /data     SQLite: queue, history, settings
                     │ /staging  one folder per job
                     ▼ /library  the music library (import target)
```

Only the app's port is published. The wrapper's two ports are reachable from
the app container only.

## Repository layout

```
compose.yaml              both services, their security options
.github/
  workflows/ci.yml               tests, image build and colour check on every push
  workflows/upstream-check.yml   weekly check of the amdl and wrapper-lite pins
  scripts/check-upstream.sh      the check itself; opens issues, changes nothing
  dependabot.yml                 dependency update pull requests
.env.example              host-specific settings
scripts/
  browser-smoke.mjs       read-only browser test of the main routes
  check-accent.mjs        contrast check of every accent colour choice
wrapper/
  Dockerfile              builds wrapper-lite from source at a pinned commit; runs as user 10001
  supervisor.py           process supervisor + sign-in control API (stdlib only)
app/
  Dockerfile              frontend build, amdl download (pinned), tests, and the
                          app image
  backend/
    requirements.in       direct dependencies; requirements.txt is the generated lock
    calavera/             the core: everything but the music library
      __main__.py         starts the app, with the library if one is configured
      server.py           runs uvicorn
      config.py           deployment facts from the environment
      settings.py         user-changeable settings (one pydantic model)
      db.py               SQLite: jobs, job logs, sessions, key/value
      urls.py             Apple Music link parsing
      catalog.py          catalogue search and lookup
      memory.py           short memory for catalogue answers
      wrapper.py          client for wrapper-lite and the supervisor
      amdl.py             amdl config, process runner, output parser
      audio.py            probing, FLAC conversion and verification, tag clean-up
      naming.py           folder and file names as amdl writes them, track keys
      plan.py             which tracks of an album to download (pure functions)
      jobs.py             queue, worker and the pipeline, delivering to the device
      bundle.py           the ZIP of a download for the device, made while it is sent
      extension.py        what the core asks of the library (a Protocol)
      access.py           who may use a route: full or restricted access
      api.py              puts the app together: request guard, errors, static files
      proxy.py            the visitor's address behind a trusted reverse proxy
      context.py          the app's parts, handed to the routes
      responses.py        sending files to the browser
      routes/             the API's routes: auth, jobs (queue, downloads, events),
                          catalog, settings (also status and the Apple account)
    calavera_library/     the music library; loaded only when one is configured
      config.py           the library folder and media server, from the environment
      settings.py         the library's settings (keep_files_days, scan_after_import)
      folders.py          the never-overwrite library import and merge
      jobs.py             LibraryJobs: the job manager, importing into the library
      media.py            media-server scans after an import (Subsonic API)
      extension.py        the library's routes, status, marks and downloads
    tests/                pytest; the Dockerfile's `test` stage runs it with a
                          library and without; tests/library/ only in the first
  frontend/
    src/
      main.tsx, App.tsx   entry and routes
      lib/                api client, types, store (jobs, status, toasts), theme,
                          accent colour, the instance's name
      lib/hooks/          page logic: search, album selection, artist pages,
                          adding links, job actions, settings, sign-in
      components/         Layout (sidebar, tab bar, banners), tiles (grid spans,
                          artwork colours, Cover, Notice), AlbumTile, JobLog,
                          ArtistNames, DotsLogo (logo), Icon, Controls (switch,
                          segmented control), Confirm (alert), CoverViewer
      pages/              Search (start page), Queue, Album (song selection),
                          Artist, ArtistGroup, Song (forwards to the album),
                          Settings, Account
      styles.css          design tokens and all styles
```

## With a library and without

The backend is two packages. `calavera` is the core: search, the queue,
download, verify, convert, and delivery to the user's device. Its
`JobManager` has destination hooks that do nothing for the device.
`calavera_library` is the music library: `LibraryJobs` extends the job
manager through those hooks, and `LibraryExtension` (the shape is
`calavera/extension.py`) adds the library's routes, its part of
`/api/status`, the "in library" marks on catalogue answers and downloads
straight from the library. `create_app(library=...)` takes it; without it the
app has no library.

One image, one entry point: `python -m calavera` (`calavera/__main__.py`)
adds the library when `CALAVERA_LIBRARY_DIR` is set, and only then. The
setting decides, never whether a folder happens to be there: a library that
is configured but missing (a share that did not mount, `compose.library.yaml`
left out) stops the start with a message, so a library install never quietly
runs without its library. `compose.yaml` sets the variable to `/library`
exactly when `LIBRARY_PATH` is set in `.env`; `compose.library.yaml` mounts it.

Without the library a job's destination is always the device
(`JobManager.destinations`; the API answers 422 to "library"), and a job that
fails or is interrupted loses its files at once (`keeps_files`;
`LibraryJobs` keeps them for "Keep" and "Add missing tracks").
`/api/status` says `"library": null`, and the frontend leaves out everything
about the library (`useHasLibrary` in `lib/store.tsx`); its add buttons
download to the device.

Separately, `CALAVERA_IN_MEMORY=1` sets `data_dir` to None: the database
(queue, logs, settings) lives in memory, whatever `CALAVERA_DATA_DIR` says,
and `/api/status` says `"in_memory": true`. `compose.in-memory.yaml` sets it
and puts staging on a RAM disk.

Only `__main__.py` imports `calavera_library`; the rest of the core never
does (`test_only_the_entry_point_imports_the_library`). The Dockerfile's
`test` stage runs the suite twice, the second time without a library
(`CALAVERA_TEST_LIBRARY=0`: tests marked `library` are skipped, and
`tests/library/` is not collected).

## The job pipeline

`JobManager._run` in `jobs.py`, one job at a time; the library parts are in
`calavera_library/jobs.py`:

1. **Preflight.** Fails early, before any download, if the wrapper is not
   signed in or the library is unusable.
2. **Plan** (`plan.py`, album jobs). The catalogue says which songs exist
   and which of them Apple actually offers. Left out: songs that are not
   available, songs outside an explicit selection, and, in merge mode, tracks
   the album folder already has. A plain album job whose folder exists ends
   here as `skipped`; so does any job with nothing left to download.
   **Space** (`space.py`): the download's size is estimated from the songs'
   lengths and the quality Apple offers, at or below the user's cap, and
   checked against the free space in staging and in the library (added
   together when both are on one file system). A job that would not fit
   fails here with the numbers; the queue continues.
3. **Download.** amdl runs with a config file generated for this job and
   writes Apple Lossless files to `<staging>/<job id>/music/<Artist>/<Album>/`.
   It gets the album link when the whole album is wanted, otherwise one song
   link per wanted track, all in a single run. Its output is parsed line by
   line for progress. The job only continues if amdl exits with 0 and
   reports every requested track completed with no errors.
4. **Verify.** Every track must be ALAC, have a duration and a title tag (an
   unfinished track has none).
5. **Convert** (if FLAC is on). Per track: ffmpeg writes the FLAC, tags are
   normalised, sample rate and bit depth must match the source, and the
   decoded audio of both files must have the same MD5. Only then is the `.m4a`
   deleted.
6. **Import.** `folders.import_album` applies the library rules; in merge
   mode `folders.merge_album` adds only missing tracks to an existing folder,
   and nothing if the folder's files carry another barcode than the new ones
   (another edition under the same title). Planning makes the same check
   against Apple's barcode for the album, so such a job does not download.
   Both write into a workspace, `<library>/.calavera-incoming/<token>/`:
   the album (with its artist folder, if that is new) is built and checked
   there, then renamed into place; merged tracks are hard-linked into the
   album folder, which fails rather than replace a file. Afterwards the
   workspace is cleaned up by `_Workspace.discard`, the module's only
   deleting function: it works through folder handles inside the workspace,
   never follows symlinks, removes only entries whose receipt (device,
   inode, and for files size and modification time) it took when it created
   them, and removes folders only with `rmdir`, so only when empty.
   `tests/library/test_folders_safety.py` checks these rules, and checks the
   source for deleting or renaming calls anywhere else in `folders.py`. A library
   spread over several file systems (mergerfs, for one) may refuse the
   rename or link out of the workspace; the import then falls back to a
   hidden folder or file next to the album, which it never deletes.
7. **Clean up.** Staging is deleted when everything was imported, kept
   otherwise.

Job options, stored with the job: `track_ids` (only these songs), `merge`
(may add to an existing album folder; set for song selections, single songs
and the "add missing" / "keep tracks" actions), `resume`, `destination`, and `files` (with restricted access only:
the file settings that browser chose, applied over the saved ones when the job
runs; a retry keeps them).

**Downloads to the device.** A job with `destination: "device"` skips
everything that asks the library (the preflight check, the existing folder,
the barcode, tracks already there) and stops after step 5 as `ready`: the
files stay in staging for the browser to fetch.

- `GET /api/jobs/{id}/download` sends the file itself when the job has one
  track, so it can resume (Range), and otherwise a ZIP of the album folders
  (`bundle.py`). The ZIP is *stored*, since FLAC and ALAC are compressed
  already, and made while it is sent: nothing more is written to disk, and
  `bundle.zip_size` works out its exact length beforehand for the
  Content-Length. A ZIP cannot resume, hence
- `GET /api/jobs/{id}/files` and `/files/{index}`: the same files one by one,
  addressed by their place in the list, never by a path from the request.
- A download sent to its end sets the job's `fetched_at` (a background task
  of the response: if the browser leaves early, sending fails and it never
  runs). One by one, that is once every audio file was sent; a Range request
  counts when it reaches the file's last byte, so a resumed file counts. The
  server cannot know that the browser saved the file, only that it was sent,
  so with `delete_after_download` (on by default) the files go
  `FETCHED_GRACE` (10 minutes) later: time to download again, or on another
  device.
- Otherwise they go `keep_ready_hours` (24 by default) after the job
  finished. A sweep at start and every 2 minutes deletes them; *Discard*
  does at once.
- For a job whose album is in the library (`done`, or `skipped` because it
  was there), the same `/download` reads from the library instead: the folder
  named in the job's result, as a ZIP, or for a song job the song's file
  (found by its name, as the album page does). The folder must resolve to a
  place inside the library; Apple and staging are not involved, and the
  library is only read.
- *Add to library* on a ready job is the import above with the destination
  dropped: it resumes from the staged files.

**Resuming.** `POST /api/jobs/{id}/import` re-runs a finished job in merge
mode. If the job still has tracks in staging, nothing is downloaded: tracks
that do not decode completely are dropped, the rest go through steps 4 to 7.
That is "Keep N tracks" after a failed download. Without staged tracks the
job runs from the start in merge mode ("Add missing tracks").

Each stage is one method. A new stage is a new method called from `_run`.

**Media server scan.** After a job imports anything, `_run` asks
`media.MediaServer` (if one is set up, under Settings or with `SUBSONIC_*`)
for a scan and moves on. One
background task runs the scans: it waits for a scan that is already running
(it may have missed the new folder), calls Subsonic's `startScan`, and polls
`getScanStatus` until the scan is over, then writes the outcome into the
log of each job that asked. Requests arriving meanwhile are covered by one
more scan. Errors go into those logs only; a job never fails because of its
media server.

### Why Calavera converts instead of amdl

amdl can convert to FLAC itself, but it deletes the original without checking
the result. Calavera runs the same ffmpeg command and adds the verification,
and it rewrites ffmpeg's generic tag names into the ones FLAC tools expect
(`ALBUMARTISTSORT`, `TRACKTOTAL`, front-cover picture type, no MP4 container
leftovers).

### Why per-job staging

Each job has its own amdl config pointing at its own folder, so "which files
belong to this job" is never inferred from timestamps, and a failed job cannot
contaminate the next one.

## State

| What | Where | Lost when |
|---|---|---|
| Apple session | `wrapper-session` volume | `docker compose down -v` |
| Supervisor control token | `control` volume | same; recreated on start |
| Queue, history, logs, settings, password hash, sessions, the media server set up in the UI (with its password) | `/data/calavera.db` (SQLite, WAL; the `data` volume or `DATA_PATH`) | the file is deleted |
| Downloads in progress | `STAGING_PATH/<job id>/` | job finishes or is discarded; kept files of jobs that did not import expire after `keep_files_days`, device downloads after `keep_ready_hours` |

On start, jobs found in `running` state are marked `interrupted`. The sweeper
(every two minutes) deletes expired files and staging folders named like a
job id that belong to no job; nothing else in `STAGING_PATH` is touched.

## Live updates

`GET /api/events` is a Server-Sent Events stream of four event types:
`job` (full job object), `removed` (job id), `log` (one log line) and
`session` (a browser was renamed). The
frontend loads the job list once and then applies events; on every reconnect
it reloads the list. Progress events are throttled to about three per second.
A stream ends after five minutes and the browser opens a new one by itself;
a login proxy in front checks the sign-in again at that moment.

## Sign-in

```
browser ─POST /api/account/login─▶ app ─POST /login─▶ supervisor
                                                         │ stops the serving wrapper-lite
                                                         │ runs: wrapper-lite, with --login <id>:<pw> --code-from-file
                                                         │   in a named pipe (LITE_ARGS_FILE), not on its command line
                                                         │ sees "2FA: true" in its output
browser ◀─ status: awaiting_2fa (polled via /api/status) ┘
browser ─POST /api/account/code──▶ app ─POST /login/2fa─▶ supervisor writes 2fa.txt
                                                         │ wrapper-lite reads it, stores tokens, exits 0
                                                         └ supervisor starts the serving wrapper-lite again
```

Apple can stop accepting a session while wrapper-lite keeps running and its
`/status` still lists the storefronts. The supervisor therefore reads
wrapper-lite's log (`AuthWatch`): a token refresh in which Apple sent no
music token, or a refused decryption key (`Invalid CKC error`), marks the
session as refused; the next key handed out clears both signs, as does a
sign-in, and a good refresh clears its own. `/health` reports this as `auth`.
The app counts the wrapper as ready only when it lists storefronts and
`auth.ok` holds. The state lives in the supervisor's memory: after a restart
of the wrapper container it is found again at the next download or refresh.
wrapper-lite refreshes the token once a day (`TOKEN_REFRESH_S`; its own
default is every 30 minutes): in Calavera only lyrics use it.

Before it starts wrapper-lite, and before a sign-in, the supervisor compares
its clock with the `Date` header of a `HEAD` request to `music.apple.com`,
without checking the certificate (a clock years off would fail that check;
the date is only compared). While they differ by more than a minute, or no
answer comes, it waits and checks every 15 seconds: phase
`waiting_for_clock`, with the reason in `clock`. A sign-in is refused with
that reason. Once running, wrapper-lite is not checked again.

`python3 /app/supervisor.py health` is the wrapper's Docker health check. It
asks `/health` with the token from the `control` volume and fails when the
supervisor does not answer, the volumes are not writable, it waits for the
clock, `auth.ok` is false, or wrapper-lite exited quickly three times in a
row. Not being signed in counts as healthy. At start the supervisor also
logs any option of `compose.yaml` it runs without that it can see (a
writable image, missing RAM disks, `no-new-privileges`, capabilities, root).

The supervisor requires a bearer token on every request. It creates the token
on first start in the `control` volume, which only these two containers mount.
The password exists in the supervisor only until wrapper-lite has read it
from the pipe, and it is masked in any wrapper output that echoes it.

## Going easy on Apple's catalogue

One page costs few requests: a search, an album or an artist one, a page of
an artist's group one per 100 releases as it is scrolled to. Finding the
releases outside Apple's grouping costs one per 100 releases and per 100 in
each group (see "Artist pages"). `catalog.py` holds two safeguards:

- If Apple answers "too many requests" (HTTP 429), nothing more is sent
  until the pause it names is over (at least one minute, at most fifteen).
  Requests in that time fail at once with a message saying so.
- The search for releases outside Apple's grouping stops at 300 releases
  (`ARTIST_ALBUMS`).

`memory.py` keeps Apple's answers for a while, so that going back to a page
does not ask again: searches and artist pages for 15 minutes, albums for an
hour, an album's quality for a day, at most 300 answers. They are held in the
process only; a restart forgets them.

- Reloading a page in the browser, or pressing the Search button, asks Apple
  afresh (`fresh=1` on the catalogue routes; `lib/api.ts` adds it for the
  page that was reloaded).
- If Apple cannot be reached, or has asked for a pause, an answer up to a
  day old is shown with a line saying when it is from (`stale_since`,
  `components/StaleNote.tsx`). Something Apple says no longer exists is
  forgotten instead.
- "In library" is not remembered: it is worked out from the library folder
  on every request.
- A track is recognised by its file name, which amdl numbers by the position
  on the whole album (`position` on an album's tracks), so disc 2 does not
  start at 01 again. A song looked up without its album has no position; past
  disc 1 its file is found by title plus the disc and track number in the
  tags (`folders.find_song`).
- A download never plans from memory. `jobs.py` asks the catalogue directly,
  so during a pause a new job fails with the pause message and can be
  retried afterwards.

An album page also shows the quality on offer in numbers. Apple's
catalogue only says "lossless" (up to 24-bit / 48 kHz) or "hi-res lossless"
(24-bit, above 48 kHz); the numbers are in a song's stream description, a
small playlist file on Apple's download servers. The album request already
returns the address of the public one, so `Catalog.album_quality` costs one
download of that file for one song (the first with the album's best quality)
and no further catalogue request. The page asks for it after it has appeared,
and shows the tag alone if no answer comes. Other songs of the album are
assumed to match.

The public file is right for lossless albums but can leave out an album's
hi-res versions. Those are listed in full only in the description Apple
gives a signed-in device, which the downloader gets through the wrapper.
Calavera does not ask for that one while browsing, so that browsing stays
anonymous. A hi-res album whose public file names no hi-res rate therefore
shows the range of rates hi-res can have, "24-bit / 88.2–192 kHz". If the
file names one, the range starts there ("96–192 kHz"), and 192 kHz, the
highest there is, stands alone.

Unrelated to Apple, the queue page shows its history 50 jobs at a time
(`HISTORY_STEP` in `pages/Queue.tsx`).

## Artist pages

Laid out as in Apple's Music app. `pages/Artist.tsx` shows a row
(`components/Shelf.tsx`) for each group of Apple's own grouping of the
artist's releases (`views` on the artist): albums, singles and EPs, live
albums, compilations, appears on. Apple sends the first few of each group
with the artist, so the page needs one request. Each row leads to the whole
group, `/artist/<id>/<group>` (`pages/ArtistGroup.tsx`), which fetches 100
releases at a time as the end of the list comes near and keeps what it has
loaded, and where it was scrolled to, for the way back from an album.

Apple's grouping leaves out releases it counts as another edition of one it
shows: a deluxe or standard edition, a remaster, a re-release on another
label, or a single next to the EP with the same song. So that nothing is hidden, the group page also asks for
`/api/catalog/artists/<id>/others`: `catalog.artist_albums` reads the full
list (`/artists/<id>/albums`) and every page of the grouping, and returns the
releases in the list but not in the grouping. Each joins the group of the
release with the same title; without one it goes by its title (" - Single"
or " - EP" at the end, or Apple's single flag, which Apple sets only for
one-song releases, make it a single; anything else is an album). The group
page mixes them in next to the release with the same title, or else at
their date, once the list has loaded down to that date, so that nothing
moves above what is being read. Their cards carry an *Other release* tag
that explains itself when tapped (a `popover`). The album page shows the tag
too, wherever it was opened from: a tagged card passes it on with the link
(router state), so it shows at once; otherwise the page asks
`/api/catalog/albums/<id>/other-release` once it is shown, which checks the
same `others` answer for up to three of the album's artists. That takes a few
requests per artist, remembered like an artist page, and none when the
artist's pages were just seen. Every album page names the label in the line
under the title.

*All releases* under the artist's name opens `/artist/<id>/all`: every
release Apple lists for the artist in one grid, newest first. Apple sorts the
full list itself (`sort=-releaseDate`), so this page also loads 100 at a time
as it is scrolled. Nothing is left out there; the releases outside Apple's
grouping (the same `others` answer) get their *Other release* tag once it
arrives.

## Artist links

Apple prints who made an album or song as one line of text (`artist`, e.g.
"A & B"). `catalog.py` also asks for the artists behind it (`artists`: ID and
name of each), and `components/ArtistNames.tsx` links each name found in the
line to `/artist/<id>`. A job stores the artists with its title (`jobs.artists`,
JSON); `db.py` adds that column to a database made before it existed. Where
Apple names no artist (compilations) the line stays plain text.

Album names link to `/album/<id>` the same way. A song has no page: its
album's ID is read from the song's Apple Music link (`songAlbumPath` in
`lib/format.ts`). A queue card of a song job knows the song's ID only and
links to `/song/<id>`, where `pages/Song.tsx` looks the album up and goes on
to it.

## Security model

- One household password and an optional second one for restricted access, no
  user accounts (`auth.py`). The main one is chosen in the
  UI on first start with a one-time setup code that the app logs, or comes
  from `CALAVERA_PASSWORD`. The database keeps its scrypt hash and the
  SHA-256 of each session token; the browser holds the token in an
  HttpOnly, SameSite=Strict cookie, valid 30 days from its last use.
  Without a session every `/api` route but `PUBLIC_API` (health, the
  sign-in) answers 401 with `"login": true`; the page itself is public. The
  event stream ends when its session does. Wrong passwords and codes are
  limited per client (5 in 5 minutes), and at most two passwords are hashed
  at once, as each takes 32 MB. `CALAVERA_LOGIN=off` drops all this
  for a login proxy in front ([DEPLOYMENT.md](DEPLOYMENT.md#a-login-in-front)).
- Each session is a row of the `sessions` table with an id of its own; the
  Account page lists, renames and ends sessions by it, and jobs keep it with
  the session's name (`session_id`, `session_name`). The token and its hash
  are never sent. The name is made from the User-Agent, so it is a hint, not
  proof; no address is stored. When a session ends, its event stream ends at
  once, and a stream sends nothing before checking its session.
- Restricted access (`access.py`): every route says who may use it, and a
  check that runs before all of them refuses a restricted session whatever is
  not marked for it, so also a route where the mark was forgotten. What it
  may use shows it less: `ctx.restricted_id()` limits jobs and events to its
  own (others answer 404), `ctx.library_for()` is None for it, and
  `/api/status` leaves out the account, the library and the disks. Its jobs
  are marked `restricted` and go to the device; that is checked when they are
  added, when they run and when someone asks to import them.
- Restricted sessions are stored under another hash of their token than full
  ones. Calavera 0.19 has the same table but only knows full access; after
  going back to it, these tokens fit nothing.
- A browser with restricted access says once whose it is (`sessions.person`,
  apart from the browser's name). It is a label for whoever has full access
  and decides nothing.
- A request with the header `X-Calavera-Access` never gets more than
  restricted access (`access.restricted_only`), whatever the header's value.
  A reverse proxy adds it to limit a host name. It is decided in
  `ctx.session()`, which has no full session for such a request, so
  everything built on it follows. The main password is not even compared
  there, setup answers 404, and with `CALAVERA_LOGIN=off` nothing answers. The
  header only ever takes access away, so it needs no trust; a header that
  gives access must never be added this way.
- Behind a reverse proxy all browsers share one address, and with it the
  limit on wrong passwords, unless the proxy is in
  `CALAVERA_TRUSTED_PROXIES`: only then is its `X-Forwarded-For` believed,
  read from the right (`proxy.py`). IPv6 addresses count per /64. Requests
  with `X-Calavera-Access` are counted apart, and all of them together have a
  limit of 30, so nobody there locks anyone out of the main sign-in. Browsers
  already signed in are not affected. An attempt counts before the password is checked, and a right
  password does not clear the wrong ones before it.
- The frontend's `Gate` (`components/Gate.tsx`) renders the sign-in or setup
  page until the browser is signed in; a 401 with `"login"` reloads into it.
  Any other 401, or a redirect, comes from a login proxy: the frontend shows
  *You were signed out* and stops its event stream and polling until a
  reload (`lib/api.ts`).
- Requests whose `Host` header is not an IP address, a name in
  `ALLOWED_HOSTS` or `localhost` are refused with 421. This stops
  DNS rebinding: a page whose domain is made to resolve to Calavera's address
  sends its own domain as `Host` (and `Origin`), so the Origin check alone
  would let it through.
- State-changing requests whose `Origin` header names another site are
  refused, so a web page open in the same browser cannot drive Calavera.
  Their bodies are limited to 64 KiB and must state their length.
- The media server's password (`calavera_library/extension.py`) is taken
  by `PUT /api/media-server` but never sent back. Subsonic's sign-in needs
  the password itself, so the database keeps it as it is, like `.env`
  would; encrypting it would need a key stored next to it. Before saving,
  Calavera tests the details, so a signed-in user can have it send a few
  Subsonic requests to an address of their choosing.
- Catalogue ids in addresses must be digits before they go into a request
  to Apple.
- An event stream ends after five minutes, so after a sign-out at the login
  proxy it keeps sending queue updates for at most that long.
- A Content-Security-Policy allows the page's own files and artwork from
  Apple's image CDN only, and forbids framing. Refused requests carry the
  same headers.
- wrapper-lite's API (port 12340) has no password. The wrapper container is
  therefore only on its own Compose network, `wrapper`, which it shares with
  the app; a proxy or media server added to the app's network cannot reach
  it. The supervisor (12341) requires the token in the shared `control`
  volume. Its log, also shown in the UI, leaves out the parts of tokens
  wrapper-lite prints, the password during a sign-in and the Apple ID.
- Both containers run without Linux capabilities and with
  `no-new-privileges`: the app as `PUID:PGID`, the wrapper as user `10001`.
  Both have memory and process limits, and neither image has setuid
  programs. Both images run read-only: the app writes only to `/data`,
  `/staging`, `/library` and a `/tmp` in memory; the wrapper only to its two
  volumes and two small RAM disks that wrapper-lite's launcher needs
  (`rootfs/etc`, `rootfs/dev`).
- Base images are pinned by digest, Python packages by hash
  (`pip install --require-hashes`), amdl and the Android NDK by SHA-256,
  wrapper-lite by commit and GitHub Actions by commit.
- The wrapper container is not privileged but runs with seccomp and AppArmor
  unconfined and unmasked `/proc`, which wrapper-lite's rootless launcher
  needs to create its namespaces (it maps its own user to root inside them).
  Because the user is not root, the unmasked `/proc` gives no write access to
  the host's kernel settings, also not from inside those namespaces.
- The image prepares the wrapper's volume mount points owned by `10001`, and
  Docker copies that ownership into new volumes. On start the supervisor
  checks it can write every file in them; if not (volumes from 0.5.0), it does
  not start wrapper-lite and reports the one-time `chown` instead (phase
  `needs_fix`).

## Interface design

Pages are grids of rounded tiles ("bento"), following Apple's Human Interface
Guidelines. All styles are in `styles.css`, built on the tokens at its top.

- **Colour:** iOS's semantic colours: a grey page, tiles a step lighter,
  labels at full and 60 % strength, hairline separators. Light and dark follow
  the system unless chosen in Settings.
- **Type:** the system font (SF Pro on Apple devices; no web fonts), sizes in
  rem and `-apple-system-body` on Safari, so the device's text size applies.
  Large page titles; hierarchy by size and weight, not borders.
- **Layout:** a page is one column of blocks (title, search field, notices,
  grids, section headings) with the same distance `--gap` between any two;
  section headings get a larger space above. Grids have 2, 4 or 6 columns
  depending on the width of the content (container queries), and every tile
  states its span at each (`span()` in `components/tiles.tsx`). The document
  order is the reading order at every width. Few tiles: a tile is one piece of
  information or one task, and facts that belong to something (an album's
  year, quality, library state) sit in its tile as text and labels.
- **Navigation:** a translucent sidebar on wide screens, with the status of
  Apple Music, the library and the live connection at its foot; a tab bar on
  phones. Search is the start page.
- **Artwork colours:** tiles showing one cover (the album page, the top
  search result, the download in progress) take the background and text
  colours Apple picked from it, when the text has 4.5:1 contrast on it.
- **Behaviour:** 44 pt touch targets, 17 px inputs, safe-area insets, iOS
  switches, segmented controls and alerts, a confirmation before destructive
  actions, status in words and symbols as well as colour,
  `prefers-reduced-motion`, `prefers-reduced-transparency` and
  `prefers-contrast` respected.

Icons are drawn in `components/Icon.tsx` in the manner of SF Symbols (SF
Symbols themselves may only be used in apps on Apple platforms).

The accent is monochrome by default, or one of a few colours (Settings →
Appearance). `lib/accentColour.ts` calculates every shade in the OKLCH colour
model, where a fixed lightness looks equally light at every hue, and moves a
shade further where a hue still needs it for contrast:

- `--ac-b-*`: the accent, for buttons, links and all-good status. Text on it
  is white in the light appearance and black in the dark one.
- `--ac-b2-*`: the second colour, for status that needs attention, at the hue
  of the logo's highlight.
- `--ac-dot-*`: the logo's three dot colours, a light and a dark set.

In monochrome the second colour and the logo keep the shades of the default
hue, so they stay in colour. The shades are set as variables on the root
element, which the tokens in `styles.css` read, with monochrome as their
fallback. The choice is a setting on the server (`accent`: a hue, or null
for monochrome), for every browser, and `GET /api/auth` gives it so the
sign-in page shows it too. Each browser keeps a copy in local storage
together with the calculated shades, so `head/theme.js` can apply them
before first paint.

The logo (`components/DotsLogo.tsx`, drawn from
`components/halftone-skull.svg`) is a halftone skull and crossbones in dots of
three colours: edge, bone and highlight. Each keeps the distance in hue,
lightness and chroma from the accent that the drawing has at the default hue,
so the default's dark set is the drawing's own colours and every other hue
turns all three together. On a light page the bone is dark and the other two
are deeper, so it shows on both. Its box is a square cropped close around
the dots, so the skull fills whatever size it is drawn at.
`head/favicon.svg` is the logo in the default shades, with the light or
dark set chosen by the browser's own appearance, and the smallest dots drawn
a little larger so they still show as dots at 16 px; with a colour chosen,
`lib/accent.ts` draws the tab icon in its shades. `head/apple-touch-icon.png`
(180 × 180, for the iOS home screen) is the logo on the drawing's dark tile.

`scripts/check-accent.mjs` checks the contrast of every hue and of
monochrome, that the fallbacks in `styles.css` match the calculation, that the
logo's default shades are the drawing's, and that `head/favicon.svg` is up
to date (`scripts/favicon.mjs` writes it).

## Extending

| To add… | Touch |
|---|---|
| a setting | `settings.py` (field + default; a library one in `calavera_library/settings.py`), where it is used, `pages/Settings.tsx`, `lib/types.ts` |
| a pipeline stage | a method in `jobs.py`, called from `_run`; a label in `STAGE` in `pages/Queue.tsx` |
| a link type (e.g. playlists) | `urls.py` (`SUPPORTED_KINDS`), `JobManager._collect` (folder layout), `_describe` |
| an API endpoint | the area's module in `routes/`, marked with `@access(...)` (and listed in `tests/test_restricted.py` if restricted access may use it), `lib/api.ts`, `lib/types.ts` |
| a page | `pages/`, a `<Route>` in `App.tsx`, optionally `NAV` in `Layout.tsx` |
| a colour or theme | the token block at the top of `styles.css`; accent shades in `lib/accentColour.ts` |
