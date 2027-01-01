# Using Calavera

How to use Calavera once it runs. Installing and setting it up is in
[DEPLOYMENT.md](DEPLOYMENT.md).

- [Signing in](#signing-in)
- [Search and artist pages](#search-and-artist-pages)
- [Album pages](#album-pages)
- [Downloading to your device](#downloading-to-your-device)
- [The queue](#the-queue)
- [Settings](#settings)
- [Library rules](#library-rules)
- [Media server scans](#media-server-scans)

## Signing in

There are two sign-ins: Calavera's own password, which every browser needs,
and the Apple Music account, which Calavera downloads with.

### Calavera's password

On first start, Calavera asks you to choose its password, with a setup code
from its log (`docker compose logs app | grep "setup code"`). A sign-in
lasts 30 days from its last use. Under **Account → Calavera**, *Change…*
changes the password (and signs out every other browser), and *Sign out*
signs out this browser.

**Signed-in browsers** lists every browser that is signed in, with when it
signed in and was last used. Each has a name made from what the browser says
it is (*Safari on iPhone*), which can be wrong: *Rename* gives it a better
one. *Sign out* ends one session, *Sign out others* all but this one. Whoever
knows the password can sign in again, so to keep someone out, change the
password as well. The Queue shows from which browser a download was added;
the name stays with the download after that browser signed out.

With the password in `.env` (`APP_PASSWORD`), changing it there signs nobody
out: use *Sign out others* after it.

#### Restricted access

A second password, for people in your household who should be able to
download music without touching your library or your Apple account. It is off
until you set it: **Account → Restricted access → Set up…**. They sign in on
the same page, in the same field; the password decides.

| With restricted access | |
|---|---|
| Can | search and browse; download to their device; see, cancel, retry and remove what this browser added; sign out; choose what its files are like (sample rate, cover art, lyrics, FLAC) and light or dark |
| Cannot | add to the library, or see what is in it; see other downloads; change your settings; reach the Apple account, the media server or the signed-in browsers |

- With full access you see every download in the Queue, and which browser
  added it. Tell the people who use it.
- Your downloads go first: theirs run when nothing else waits.
- One browser can have 10 downloads waiting, all of them together 20. Their
  files may take a quarter of the staging disk; a single large album may take
  more when it is the only one.
- What they choose under *Settings → Files* is kept in their browser and
  applies to what it adds from then on, never to your downloads. Whatever they
  leave alone follows your settings. They may choose a higher sample rate than
  yours.
- Each browser is asked once for a name. *Signed-in browsers* and the Queue
  then say *Anna · Safari on iPhone*. It is what they typed, not proof of who
  it is. *Rename* changes it; emptied, it is asked for again.
- To give them an address where the main password does not work at all, see
  [Restricted access only](DEPLOYMENT.md#restricted-access-only).
- They sign out at the bottom of the sidebar, or in the tab bar on a phone.
  Signing such a browser out, there or from the list, cancels its waiting
  downloads. One that runs already finishes, and its files are deleted as
  usual. After signing in again its list starts empty.
- Changing the password signs out everyone who used the old one, and
  *Turn off* ends restricted access. Changing the main password leaves these
  browsers signed in.
- Everything is downloaded with your Apple account. Whether you may do that
  for others depends on Apple's terms and the law where you live; see
  [Before you use it](../README.md#before-you-use-it).

#### Forgotten password

If the password is forgotten:

```bash
docker compose exec app python -m calavera reset-password
```

### Apple Music

**Account → Sign in.** Enter the Apple ID and password; if Apple asks for
two-factor authentication a code field appears, with ten minutes to enter
the 6-digit code.

- The Apple password goes from your browser to Calavera, on to the wrapper
  container, and is handed to wrapper-lite through a named pipe on a RAM
  disk. It is not written to disk, not logged, not in the process list, and
  not kept in memory after the sign-in process has read it.
- The UI is served over plain HTTP. On a network you do not trust, use the
  terminal instead:
  `docker compose exec wrapper python3 /app/supervisor.py login`
- What is kept is Apple's session, in the `wrapper-session` Docker volume. It
  survives restarts and rebuilds, but not `docker compose down -v`.
- Apple can end the session on its side, for example after the server ran
  with a wrong clock. The wrapper then keeps running, but Apple stops
  renewing its token and refuses decryption keys. Calavera notices both in
  the wrapper's log: the account shows *Session expired*, and the Account
  and Queue pages say since when. *Sign in again* fixes it. The token is
  renewed once a day, so while nothing is downloaded this can take a day to
  show.
- Once Apple has refused the session, the running download stops and the
  rest of the queue waits: Calavera starts no more downloads until you sign
  in again, then goes on by itself. If you think it was a passing fault,
  `docker compose restart wrapper` forgets the refusal and lets the queue try
  once more.
- *Sign out of Apple* on the Account page stops the wrapper and deletes the
  session from the server. Not while a download runs. Apple is not told
  and may still list the device: remove it at <https://account.apple.com>.
- When Apple refuses a sign-in, the Account page shows Apple's reason. A
  session you had before is kept, and downloads go on if Apple still accepts
  it.
- Apple IDs protected by hardware security keys cannot sign in: Apple issues
  no 6-digit codes for them.

## Search and artist pages

**Search** is the start page: type an artist, album or song, or paste a
link. Paste several links at once and *Add to library* queues them
together.

- The **+** button on an album or song adds it to your library; a checkmark
  marks albums whose folder already exists. The download arrow always means
  *to this device*: on an album page and in the queue.
- Tap a cover or title to open the album, an artist's name to open the
  artist's page. Artist and album names link to their pages everywhere,
  including the download history.
- An artist's page is laid out as in Apple's Music app: a row each for
  albums, singles and EPs, live albums, compilations and appearances. *See
  all* shows the whole group, loading more as you scroll; *All releases*
  lists everything newest first.
- Nothing Apple lists is left out: releases Apple's own grouping skips are
  mixed into their group with an *Other release* tag (tap it for why); their
  album pages carry the tag too.
- Pages you return to are remembered for a while (a search or an artist page
  for 15 minutes, an album for an hour) instead of asked for again.
  Reloading the page in your browser, or pressing *Search*, asks Apple
  afresh. If Apple asks for a pause, Calavera keeps it.

## Album pages

Year, label, quality and library state under the title, then every song
with a checkmark.

- Everything not yet in your library starts selected; untick what you do
  not want. *Add to library* adds the ticked songs the library does not
  have; *Download* downloads every ticked song to this device, also ones the
  library has.
- Songs Apple lists but does not offer (greyed out in its own apps) cannot
  be ticked, and are left out of whole-album downloads.
- The quality line says what Apple offers the album in; Calavera downloads
  up to the cap in Settings.
- Next to the buttons is the album's folder in the library. Calavera
  recognises an album only by that exact folder name (capitals aside), so an
  album you got elsewhere is found once its folder is renamed to match.
- Click the cover to see it large; right-click to save it as
  `Artist - Album.jpg`.

## Downloading to your device

Press the download arrow and stay where you are: the button shows the
progress, and when the files are ready the browser saves them, one song as
its file, more as a ZIP.

- Keep Calavera open in that tab until then. A tab in the background, or a
  phone that slept, saves them when you come back.
- Chrome and Brave ask once whether Calavera may download several files.
- A download the browser held back can be saved with the **Save** button
  that the download button turns into, or from the Queue.

## The queue

What is downloading, with its progress, what is up next, what is ready to
download to your device, and the history by day. Jobs run one at a time, and
the queue survives restarts. Tap an entry for its details, actions and log.

- A download for your device is deleted from the server 10 minutes after you
  downloaded it completely, and after a day if you never do (both in
  Settings).
- If the ZIP download breaks off, *Show single files* offers the songs one by
  one, and *Add to library* puts them into the library after all.
- An entry whose album is in your library downloads straight from there,
  without asking Apple again.

| Status | Meaning |
|---|---|
| In library | Downloaded, verified, and copied to the library. A *partial* tag means some songs of the album are not available on Apple Music; the card says how many. |
| Already in library | The album folder exists; nothing was changed and usually nothing was downloaded. *Add missing tracks* adds the songs the folder lacks. |
| Failed | See the message and the log; the log keeps earlier runs of the job. A track that fails unexpectedly stops the import: nothing partial is imported on its own. If some tracks did finish, *Keep N tracks* imports those; otherwise retry, discard or remove the job. |
| Canceled / Interrupted | Stopped by you, or by a restart. *Retry* runs it again. |

## Settings

- **Files:** highest sample rate (up to 24-bit / 192 kHz; 96 kHz unless
  changed), cover size, lyrics, and FLAC on or off. With FLAC on, each track
  is converted from Apple Lossless and verified to decode to identical audio
  before the original is deleted; off keeps Apple Lossless (`.m4a`). Synced
  lyrics, cover art and tags are embedded, with standard FLAC tag names.
- **Store and language:** the store search looks in, and the metadata
  language, chosen from what Apple offers. The language sets titles, genres
  and folder names of new downloads; many choose English for genres.
- **Storage:** free space on the library's and staging's disks, and how
  long downloaded files are kept.
- **Media server:** see [below](#media-server-scans).
- **Appearance:** the name of your Calavera, above the navigation, in the
  browser tab and on the sign-in page, and the accent colour (monochrome or
  one of eight colours): both for every browser. Then light, dark or
  automatic, and whether the skulls in the background drift: these two are
  kept in your browser, not on the server. They drift only while downloads
  are queued or running, and on the sign-in page until you type; they slow
  to a stop where they are, and set off again from there.

## Library rules

Albums are stored as `<library>/<Artist>/<Album>/NN. Title.flac` plus
`cover.jpg`.

- Existing files and folders are never overwritten, renamed or deleted.
- An existing artist folder is reused (matched case-insensitively).
- An existing album folder means a whole-album download is skipped.
  "Already exists" means *the same folder name*: `Album (Deluxe Edition)`
  and `Album` are different albums, and so is an album you keep under
  another naming scheme.
- Tracks are added to an existing album folder only when you ask for exactly
  that: by choosing songs, by downloading a single song, or with *Add missing
  tracks* / *Keep N tracks*. Only tracks that are not there yet are added. A
  track counts as present if a file with the same name exists in any audio
  format, so an album you hold as `.m4a` is not doubled up with `.flac`
  files. An existing cover image is kept.
- A single song is stored in its album's folder. A later whole-album
  download is then reported as *Already in library*; use *Add missing
  tracks* to get the rest.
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

## Media server scans

A media server notices new files by watching the file system, which does
not work across a network share: Navidrome on another machine never hears
of an album Calavera writes to the share. With a server that speaks the Subsonic
API set up (Navidrome, gonic and others), Calavera asks it to scan after
each import, and the album shows up as soon as that scan is done (usually
seconds).

- **Setting it up:** *Settings → Media server → Set up…*. Enter the server's
  address (e.g. `https://music.home.example` or `http://192.168.1.20:4533`),
  a user that may start scans (in Navidrome: an admin), and its password.
  *Test and save* checks that Calavera can reach the server, sign in and
  start scans, and saves only then. More on the address:
  [DEPLOYMENT.md](DEPLOYMENT.md#4-media-server-scans).
- *Change…* edits it (leave the password empty to keep it), *Remove* forgets
  it. A server set in `.env` (`SUBSONIC_*`) is shown, but changed there.
- *Test connection* checks it again at any time.
- The *Scan after each import* switch turns the automatic scans off and on;
  *Scan now* starts a scan by hand, also when the switch is off.
- Albums imported while a scan runs are covered by one more scan after it.
  The job's log says when the scan was asked for and when it finished; a
  media server that cannot be reached never fails a job.
