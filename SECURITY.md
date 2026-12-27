# Security

## Reporting a vulnerability

Please report it privately, not in a public issue: on the repository's
**Security** tab, choose **Report a vulnerability**. Say what you found, how
to reproduce it and which version or commit you used.

Calavera is a personal project maintained in spare time. Reports are read
and answered as soon as that allows; there is no guaranteed response time.

Only the latest release and the `main` branch receive fixes.

## What Calavera protects, and what it does not

Calavera is built to run on a private network. These points are by design
and described in the [README](README.md) and in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md); they are not vulnerabilities:

- The web UI's login is one household password (or none, with
  `LOGIN=off` behind a login proxy). Until it is chosen, the setup page
  needs a code from the server's log. Everyone who signs in with it has
  full access; the list of signed-in browsers tells browsers apart, not
  people.
- The optional second password gives restricted access: search, and downloads
  to the device. Whoever has it can use your Apple account's downloads within
  the limits below, and learns that Calavera runs here, its version, its name
  and whether downloads work. All who use it share that password; it is meant
  for a household, not for strangers.
- A reverse proxy can limit a host name to restricted access
  (`X-Calavera-Access`, see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#restricted-access-only)).
  That limits the name, not the network: whoever can open Calavera's port
  directly, or a name without the header, gets the normal sign-in page.
  Someone who can open the port could also use up that name's attempts and
  so pause new sign-ins there.
- The name that a browser with restricted access gives itself is a label, not
  proof of who uses it.
- Neither password is meant to face the internet: keep Calavera on your own
  network, or behind a reverse proxy with HTTPS.
- The web UI is served over plain HTTP, so on a network you do not trust
  the password and the session cookie can be read in transit.
- The wrapper container runs with relaxed seccomp, AppArmor and `/proc`
  settings, which wrapper-lite's launcher needs to create its namespaces. It
  runs as an unprivileged user (10001) without capabilities and with
  `no-new-privileges`, so these settings do not give it the host's kernel
  settings (`/proc/sys`) or other root powers. Only the attack surface of the
  kernel itself is larger than in a default container. More in the
  [FAQ](docs/FAQ.md#why-does-the-wrapper-container-need-relaxed-security-options).
- Behind a login proxy, an open live-update stream (`/api/events`) keeps
  sending queue updates for up to five minutes after a sign-out there: the
  proxy checks the sign-in when a stream opens, and a stream ends after five
  minutes.

Worth reporting, for example:

- a way to make Calavera overwrite, rename or delete files in the library,
  or write outside the library and staging folders;
- a way for a web page on another site to act on a running Calavera;
- with the login on, any part of the API (besides the sign-in itself and
  `/api/health`) answering without a session, a way to choose the first
  password without the setup code, or the password or a session token
  readable from the database;
- with restricted access: reaching the Apple sign-in, the settings, the media
  server, the library or what is in it, the list of sessions, or a job that
  another session added; getting a file into the library; getting past the
  limits on waiting downloads; or a restricted session with full access;
- in a request with `X-Calavera-Access`: full access, or a different answer
  to the main password than to any wrong one;
- getting past the limit on wrong passwords with a made-up `X-Forwarded-For`,
  from an address that is not in `TRUSTED_PROXIES` or through a proxy that is;
- the Apple ID password or the session ending up in a log, a file or an API
  response;
- reaching the wrapper's ports from anywhere but the app container with
  the shipped `compose.yaml`, also from a container added to the app's
  network;
- a way for either container to gain root, or capabilities, on the host.
- with `compose.in-memory.yaml`: anything the app keeps beyond a restart, or
  writes anywhere but its RAM disks.

## Other projects

[amdl](https://github.com/zhaarey/apple-music-downloader),
[wrapper-lite](https://github.com/SyngUp/wrapper) and ffmpeg are
separate programs that Calavera fetches at build time. Problems in them
belong with their maintainers; a problem in how Calavera uses them belongs
here.
