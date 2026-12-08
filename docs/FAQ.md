# Frequently asked questions

- [Does Calavera run on a Raspberry Pi, or another ARM machine?](#does-calavera-run-on-a-raspberry-pi-or-another-arm-machine)
- [Why does the wrapper container need relaxed security options?](#why-does-the-wrapper-container-need-relaxed-security-options)

## Does Calavera run on a Raspberry Pi, or another ARM machine?

No. Calavera needs Linux on x86-64, so it does not run on a Raspberry Pi,
an ARM server, or Docker on an Apple Silicon Mac.

The reason is [wrapper-lite](https://github.com/WorldObservationLog/wrapper/tree/lite),
which holds the Apple Music session and decrypts the music. It loads the
x86-64 build of Apple Music's Android libraries and is compiled with an
x86-64 toolchain. Even its own QEMU launcher starts an x86-64 virtual
machine. Calavera's own part would run on ARM: in a test on a Raspberry
Pi 5, the app image built and passed its tests. Without the wrapper, though,
it cannot download anything.

Running the wrapper under x86-64 emulation (QEMU) might work, but it would
be slow, and Calavera does not support it. If wrapper-lite gains an ARM
build, Calavera will follow.

## Why does the wrapper container need relaxed security options?

`compose.yaml` runs the `wrapper` container with three of Docker's
protections turned off:

```yaml
security_opt:
  - seccomp:unconfined
  - apparmor:unconfined
  - systempaths=unconfined
```

**What they are for.** wrapper-lite's launcher starts the Android
libraries in a small sandbox of its own: it creates its own user, mount
and process namespaces, mounts `/dev/urandom` into them, and mounts a
`/proc`. Docker's defaults block each of these steps. Each option was
tested by removing it, with wrapper-lite failing at once:

| Option | Without it, wrapper-lite stops with |
|---|---|
| `seccomp:unconfined` | `unshare: Operation not permitted` |
| `apparmor:unconfined` | `mount /dev/urandom failed: Permission denied` |
| `systempaths=unconfined` | `mount proc failed: Operation not permitted` |

So the options can't be left out. A narrower seccomp or AppArmor profile
that allows only these steps would be possible, but it would depend on the
host's kernel and AppArmor version, and it would break whenever
wrapper-lite changes.

**What still protects the host.** The container is not `privileged`, and
the other limits stay in place:

- It runs as an unprivileged user (10001, not a user of the host), with
  no Linux capabilities and `no-new-privileges`, so it cannot gain any.
- Because it is not root, the unmasked `/proc` gives it no write access to
  the host's kernel settings (`/proc/sys`, `sysrq-trigger`), not even from
  inside its own namespaces.
- Its image is read-only and has no setuid programs. It writes only to its
  two volumes and two small RAM disks.
- It has memory and process limits, and no port on the host: only the app
  container reaches it, on Compose's internal network.

For comparison, upstream's own `compose.yaml` runs wrapper-lite as root,
also with seccomp off.

**What remains.** The process may create user namespaces and use system
calls that Docker would otherwise filter. That makes the attack surface of
the host's kernel larger than in a default container. A kernel bug in one
of those calls is the risk to weigh. Keeping the host's kernel up to date
is the best protection.

The same options are explained in short in `compose.yaml`, and with the
rest of Calavera's security in [ARCHITECTURE.md](ARCHITECTURE.md#security-model)
and [SECURITY.md](../SECURITY.md).
