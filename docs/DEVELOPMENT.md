# Development

Everything builds and runs in Docker; the host needs no Python or Node.

## Build and run

```bash
cp .env.example .env            # optional; for a library, point LIBRARY_PATH at a scratch folder with at least one entry
docker compose build
docker compose up -d
docker compose logs -f app
```

Use a scratch library while developing, never a real one.

## Continuous integration

`.github/workflows/ci.yml` runs on every push to `main` and every pull
request: the backend tests (with a library and without), a build of the app
image (which type-checks and builds the frontend) and the accent colour check, with the commands given
below. It does not build the wrapper image and does not talk to Apple.

## Backend tests

```bash
docker build --target test app
```

The build fails if a test fails. It runs the suite twice: with a music
library, then without (`CALAVERA_TEST_LIBRARY=0`), where tests in
`tests/library/` are not collected and tests marked `@pytest.mark.library`
are skipped. A new test that needs the library goes into `tests/library/` or
gets that mark; build the app in a test with `variants.create_app` so it
runs both ways. The tests cover link parsing, the amdl output
parser, settings validation, FLAC conversion and verification (real ffmpeg on
generated audio), the library import rules, the download plan, the catalogue
client and its memory (against canned answers, never Apple), the
database upgrade, and job messages and logs across a retry.

The supervisor's watch on the Apple session (`AuthWatch`) has its own tests,
standard library only, fed with wrapper-lite's log lines:

```bash
docker run --rm -v "$PWD/wrapper":/w:ro -w /w -e PYTHONDONTWRITEBYTECODE=1 python:3.12-slim python -m unittest -v
```

Of the API routes only the catalogue ones are tested (with their memory,
against a stand-in for Apple). Not covered by automated tests: the other
routes, the job pipeline as a whole and the rest of the supervisor. They were exercised by hand; see "Manual checks" below.

## Browser smoke test

`scripts/browser-smoke.mjs` drives a headless Chrome through a running
Calavera: redirect of unknown paths, navigation clicks, the back button,
search from the URL, an artist page, the account page, and console errors
(which includes Content-Security-Policy violations). It is read-only. Run it
after changing frontend dependencies or routing:

Chrome and the script run on the host network and open the UI at
`127.0.0.1:8080`, an IP address, which the UI always answers to (a name
such as `app` on the compose network gets 421). With the login on, give the
script the password as `PASSWORD`. Chrome's debugging port stays on
127.0.0.1:

```bash
BASE="http://127.0.0.1:8080"
docker run -d --name chrome --network host --shm-size=512m zenika/alpine-chrome \
  --no-sandbox --disable-gpu --disable-dev-shm-usage \
  --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 --remote-allow-origins='*' about:blank
docker run --rm --network host -e BASE="$BASE" -e CHROME_HOST=127.0.0.1 -e PASSWORD \
  -v "$PWD/scripts/browser-smoke.mjs":/t.mjs:ro node:22-alpine node /t.mjs
docker rm -f chrome
```

It needs the wrapper to be signed in (it checks search results and the
account status).

## Accent colour check

After changing `app/frontend/src/lib/accentColour.ts`, the accent tokens in
`styles.css` or the logo:

```bash
docker run --rm -v "$PWD":/w -w /w node:22-alpine node scripts/check-accent.mjs
```

It fails if any hue, or monochrome, gives accent or second-colour text less
than 4.5:1 contrast or logo dots less than 3:1, if the default shades written
into `styles.css` differ from the calculated ones, or if
`app/frontend/head/favicon.svg` is out of date. After changing the logo's
drawing or shades, rewrite the tab icon and the iOS home-screen icon with:

```bash
docker run --rm -u "$(id -u):$(id -g)" -v "$PWD":/w -w /w node:22-alpine node scripts/favicon.mjs
docker run --rm -u "$(id -u):$(id -g)" -v "$PWD/app/frontend/head":/p zenika/alpine-chrome --no-sandbox --disable-gpu \
  --headless --hide-scrollbars --window-size=180,180 --screenshot=/p/apple-touch-icon.png /p/apple-touch-icon.svg
```

### Python dependencies

`requirements.in` lists the packages Calavera uses directly;
`requirements.txt` is generated from it by `pip-compile` and pins those plus
all their sub-dependencies to a set that fits together, each with the
hashes of its files, which the image build checks (`requirements-dev.*`
adds pytest). Never edit the `.txt` files by hand. To change a dependency,
edit the `.in` file and regenerate:

```bash
cd app/backend
docker run --rm -v "$PWD":/w -w /w python:3.12-slim-bookworm sh -c \
  'pip install -q pip-tools && pip-compile -q --strip-extras --generate-hashes requirements.in && pip-compile -q --strip-extras --generate-hashes requirements-dev.in'
```

Dependabot understands this layout and regenerates the lock files in its
pull requests.

## Frontend

Type-check and build:

```bash
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD/app/frontend":/w -w /w node:22-alpine \
  sh -c 'npm ci && npm run build'
```

Live-reload dev server against a running backend (if you have Node locally):

```bash
cd app/frontend
npm ci
CALAVERA_API=http://<host>:8080 npm run dev      # http://localhost:5173
```

After changing dependencies in `package.json`, run `npm install` (as above,
in the Node container) and commit the updated `package-lock.json`; the image
build uses `npm ci`.

## API

Interactive reference: start the app with `CALAVERA_API_DOCS=1` (for
example under `environment:` in a `compose.override.yaml`) and open
`http://<host>:<port>/api/docs`. It is off by default because it loads its
scripts from a CDN, so its page cannot carry the Content-Security-Policy.

| Method and path | Purpose |
|---|---|
| `GET /api/health` | Liveness, and the version (left out for a request with `X-Calavera-Access`). |
| `GET /api/status` | Wrapper, library and staging state, with each disk's `free_bytes` and `total_bytes`; `staging.kept_bytes` and `kept_jobs` count the files of finished jobs other than device downloads. |
| `GET /api/catalog/storefronts` | Apple's stores by name, each with `default_language` and the `languages` it offers; kept for a day. |
| `GET /api/jobs` · `POST /api/jobs` | List jobs · queue links: `{"urls": [...]}`, or `{"items": [{"url": ..., "track_ids": [...]}]}` for chosen songs of an album. With restricted access, `"files": {...}` may choose `flac`, `max_sample_rate`, `lyrics` and `cover_size` for them. |
| `GET /api/jobs/{id}` | One job with its log. |
| `POST /api/jobs/{id}/cancel` · `/retry` | Cancel · run again from the start. |
| `POST /api/jobs/{id}/import` | Import what the job has or can still get, adding to an existing album folder ("Keep N tracks", "Add missing tracks"). |
| `DELETE /api/jobs/{id}/files` · `DELETE /api/jobs/{id}` | Discard staging files · remove the job. |
| `POST /api/staging/discard-kept` | Discard the files of all finished jobs except downloads waiting for a device. |
| `GET /api/events` | Server-Sent Events: `job`, `removed`, `log`. |
| `GET` · `PUT /api/settings` | Read · change settings (partial updates accepted). |
| `POST /api/account/login` · `/api/account/code` | Start a sign-in · submit the 2FA code. |
| `POST /api/account/logout` | Sign out of Apple: stops wrapper-lite and deletes its session. 409 while a download runs. |
| `GET /api/catalog/search?q=` · `/api/catalog/artists/{id}` · `/api/catalog/albums/{id}?sf=` | Catalogue. The album response lists tracks with `available` and `in_library`; the artist response has `shelves`, the first releases of each group. |
| `GET /api/catalog/artists/{id}/groups/{group}?offset=` · `/api/catalog/artists/{id}/others` | A page of an artist's group (`items`, `next`; the group `all` is every release, newest first), and the releases outside Apple's grouping. |
| `GET /api/catalog/albums/{id}/cover/{name}.jpg?sf=` | The album's cover at the largest size Apple has, fetched from Apple's image servers (no account). `name` is only there so that saving the image suggests it; `Content-Disposition` names it `Artist - Album.jpg`. |
| `GET /api/catalog/albums/{id}/other-release?sf=` | Whether Apple leaves the album out of its grouping of the releases of any of its artists (up to three): `{"other_release": true}`. A few requests per artist, remembered like an artist page. |
| `GET /api/catalog/albums/{id}/quality?sf=` | The lossless quality the album is offered in: `{"quality": {"bit_depth", "sample_rate_min", "sample_rate_max"}}`, or `null` if it cannot be told. The two rates differ for a hi-res album whose exact rate is not known. |

The catalogue routes answer from a short memory (see ARCHITECTURE.md).
`fresh=1` asks Apple regardless; `stale_since` (Unix seconds) in an answer
means Apple could not be reached and the answer is that old.

Errors are `{"error": "<message>"}` with a fitting status code.

## Conventions

- **Backend:** type hints throughout; modules stay small and single-purpose;
  blocking work (ffmpeg, file copies, hashing) goes through
  `asyncio.to_thread`; errors meant for the user are `JobError` /
  `HTTPException` with a complete sentence.
- **Frontend:** function components and hooks, no state library; server state
  lives in `lib/store.tsx`; styles use the tokens in `styles.css` only; no
  inline scripts and no web fonts (the Content-Security-Policy forbids
  them); interactive elements are at least 44 px tall on touch devices;
  destructive actions go through `useConfirm()`; status is never shown by
  colour alone; icons come from `components/Icon.tsx`, not from typed
  symbols.
- **Library safety:** anything that writes to the library goes through
  `calavera_library/folders.py` and keeps its rules. Add a test for every new rule.
- Pin versions. No `latest`.

## Manual checks

What was run by hand for 0.1.0, as a checklist for changes that touch the
pipeline:

- one-track and 13-track album downloads, FLAC on: tags, lyrics, cover,
  permissions, decoded-audio identity;
- re-queue an album that is in the library: skipped without downloading;
- an album with unavailable songs: only the available ones are downloaded,
  the result says "N of M" and how many are not available;
- choose two songs on the album page, then a third: the third is added to
  the existing folder, the first two are untouched;
- "Add missing tracks" on a skipped album; "Keep N tracks" on a failed job
  that has staged tracks, including one cut-off file that must be left out;
- cancel during download: process gone, staging removed;
- restart the app during a download: job becomes `interrupted`, retry works;
- discard files, retry, remove, clear history;
- cross-site POST refused; invalid settings rejected with a message;
- supervisor sign-in flow against a stand-in for wrapper-lite: wrong
  password, 2FA wait, bad code format, good code, concurrent sign-in refused,
  password masked in logs;
- UI screenshots in light, dark and phone width.

## Troubleshooting

See [DEPLOYMENT.md](DEPLOYMENT.md#troubleshooting).
