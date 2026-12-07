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

- The web UI has no login. Anyone who can reach its port can use it,
  including downloading to their own device what was fetched with your
  Apple account. Keep it on your own network, or behind a proxy that asks
  for a login ([how](docs/DEPLOYMENT.md#a-login-in-front)).
- The web UI is served over plain HTTP.
- The wrapper container runs with relaxed seccomp, AppArmor and `/proc`
  settings, which wrapper-lite's launcher needs to create its namespaces. It
  runs as an unprivileged user (10001) without capabilities and with
  `no-new-privileges`, so these settings do not give it the host's kernel
  settings (`/proc/sys`) or other root powers. Only the attack surface of the
  kernel itself is larger than in a default container.
- During a sign-in, the Apple ID password is visible in the wrapper
  container's process list.
- Behind a login proxy, an open live-update stream (`/api/events`) keeps
  sending queue updates for up to five minutes after a sign-out there: the
  proxy checks the sign-in when a stream opens, and a stream ends after five
  minutes.

Worth reporting, for example:

- a way to make Calavera overwrite, rename or delete files in the library,
  or write outside the library and staging folders;
- a way for a web page on another site to act on a running Calavera;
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
[wrapper-lite](https://github.com/WorldObservationLog/wrapper) and ffmpeg are
separate programs that Calavera fetches at build time. Problems in them
belong with their maintainers; a problem in how Calavera uses them belongs
here.
