# Moving from upstream uqmi to uqmid

This note is for people who run upstream uqmi on OpenWrt and install the
packages built from this repository. It says what changes, how to install,
how to keep the new packages, and how to go back.

Everything here was checked with `scripts/check-install.sh` on the x86_64
rootfs of OpenWrt 24.10.8 (opkg) and 25.12.6 (apk), against the official
package feeds of those releases. It was not tried on a router with a modem
yet: the cases for that are in `docs/hardware-test.md`.

## The packages

| package | installs | replaces |
|---|---|---|
| `uqmid` | `/usr/sbin/uqmid`, `/lib/netifd/proto/uqmid.sh`, `/lib/netifd/uqmid-watch.sh`, `/etc/hotplug.d/usbmisc/01-uqmid`, `/etc/init.d/uqmid` | nothing |
| `uqmi` | `/sbin/uqmi` (a client of uqmid), `/lib/netifd/proto/qmi.sh` (hands `proto qmi` to uqmid) | upstream `uqmi` |

The new `uqmi` package has the same name as upstream's and a higher
version (the date of this source, `2026.12.12`, against upstream's
`2025.07.30~7914da43-r2`), so opkg and apk install it as an upgrade of
upstream uqmi: the two files change owner, and no part of the old uqmi,
which opens the modem itself, stays on the router. It depends on `uqmid`.
`uqmid` depends on what upstream uqmi depended on (`kmod-usb-net`,
`kmod-usb-net-qmi-wwan`, `wwan`, libubox, libblobmsg-json) and on libubus,
libjson-c and libtalloc.

Packages that depend on `uqmi`, like `luci-proto-qmi`, stay installed and
keep working.

## What changes

- **uqmid runs all the time.** `/etc/init.d/uqmid` is enabled when the
  package is installed and starts uqmid at boot (procd restarts it if it
  stops). uqmid opens the modem and keeps its QMI client ids; nothing else
  opens `/dev/cdc-wdm*`.
- **`proto qmi` interfaces keep their configuration.** The new
  `/lib/netifd/proto/qmi.sh` hands every `proto qmi` interface to uqmid with
  the same options, so `/etc/config/network` and LuCI's QMI page need no
  change. New configurations can use `option proto 'uqmid'` with the same
  option names (see `docs/proto.md`).
- **The `uqmi` command keeps its options and its output**, byte for byte,
  but asks uqmid instead of opening the modem:
  - uqmid must be running, else `Failed to connect to uqmid` and exit
    code 2;
  - `-d` must name a modem that uqmid knows: the device of a `proto qmi` or
    `proto uqmid` interface, or one added with
    `ubus call uqmid add_modem '{"name": "...", "device": "/dev/cdc-wdm0"}'`.
    Any other device gives `Failed to open device` and exit code 2, as
    before for a missing device;
  - `--start-network`, `--stop-network`, `--set-autoconnect`,
    `--get-client-id`, `--set-client-id` and `--sync` are refused with a
    message that says why (uqmid owns the data session and the client
    ids; use `ifup`/`ifdown` or `ubus call uqmid.modem.<name> up|down`).
    `--keep-client-id` and `--release-client-id` are accepted and do
    nothing;
  - `-m` (MBIM) is ignored.
  Scripts that only read from the modem (`--get-signal-info`,
  `--get-serving-system`, `--get-iccid`, ...) work as before, and two of
  them can run at the same time.
- **Everything uqmi can do is also on ubus**, as methods of
  `uqmid.modem.<name>` (`docs/ubus-api.md`).

## Installing

Copy the two packages built for the router's architecture to `/tmp`, then:

OpenWrt 24.10 (opkg):

```
opkg update
opkg install /tmp/uqmid_*.ipk /tmp/uqmi_*.ipk
```

OpenWrt 25.12 and later (apk; the packages are not signed with the
release key):

```
apk update
apk add --allow-untrusted /tmp/uqmid-*.apk /tmp/uqmi-*.apk
```

`opkg update` or `apk update` first, because the dependencies come from
the release's feeds. On a system where uqmid is not running yet (moving
from upstream uqmi, or a uqmid that was stopped), installing only enables
and starts uqmid; bring the modem's interface up again so that netifd runs
the new handler:

```
ifup wwan
```

(`wwan` being the interface's name in `/etc/config/network`.)

Upgrading a uqmid that is running (from 2026.12.17 on): the package's
install script restarts uqmid, so that the new `/usr/sbin/uqmid` runs and
not the old one from the replaced file, and then runs `ifup` for each
`proto qmi` and `proto uqmid` interface that was up. The modem's data
connection drops for a few seconds and comes back by itself; no `ifup` by
hand. The restart is written to the system log (`logread -e uqmid`).
The package manager runs the new package's script, so this also holds
for an upgrade from 2026.12.16 or older. Before 2026.12.17 there was no
such script: after an upgrade the old daemon went on running until
`/etc/init.d/uqmid restart` and `ifup wwan` by hand.

## Keeping uqmid's uqmi

The official feeds keep upstream uqmi at a lower version, so `opkg
upgrade` and `apk upgrade` leave the new package alone; the install check
tests this. If a later release of upstream uqmi ever has a higher version,
an upgrade of all packages would bring it back and with it a uqmi that
opens the modem while uqmid holds it. To stop that:

- opkg: `opkg flag hold uqmi` (and `opkg flag user uqmi` to undo);
- apk: installing from a file already ties `uqmi` to that file: its entry
  in `/etc/apk/world` is a checksum (`uqmi><Q1...`), so `apk upgrade` keeps
  it. Keep that entry as it is.

## Going back to upstream uqmi

OpenWrt 24.10 (opkg):

```
opkg update
opkg remove --force-depends uqmi
opkg install uqmi
opkg remove uqmid
```

`--force-depends` because packages like `luci-proto-qmi` depend on
`uqmi`; the next line installs upstream's uqmi again, so their dependency
is met. If `uqmi` was put on hold, `opkg flag user uqmi` first.

OpenWrt 25.12 and later (apk):

```
apk update
apk add 'uqmi<2026'
apk del uqmid
```

`uqmi<2026` takes the highest uqmi older than this source, which is
upstream's. It stays in `/etc/apk/world` as a limit on uqmi; `apk add uqmi`
lifts it.

Then `ifup wwan` again. Interfaces that were changed to
`option proto 'uqmid'` must be set back to `option proto 'qmi'`; the
option names are the same.

The install check runs exactly these steps and checks that upstream's
`/sbin/uqmi` and `/lib/netifd/proto/qmi.sh` are back with the same content
and that nothing of uqmid is left.
