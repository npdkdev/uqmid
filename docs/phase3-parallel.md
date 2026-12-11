# Phases 3 to 6 in parallel

Phase 2 is merged on `phase2-base`. The owner asked on 2026-12-11 to run
phases 3 to 6 at the same time, split as finely as is safe, with as many
workers as there are parts. The shared branch is
`phase3-base`; each part below has its own branch from it and is merged
back by the main thread. Push only to the fork (`npdkdev/uqmid`); open
nothing upstream.

| branch | part | plan section |
|---|---|---|
| `phase3-base` | merges, shared lines, size reductions, the `nmea` glue | main thread |
| `phase3-client` | phase 3: `uqmi` as a client of uqmid | 3.4 |
| `phase3-configure` | phase 3: the `configure` options still ignored, in the daemon | 3.2 |
| `phase3-proto` | phase 3: `proto uqmid`, the `qmi.sh` hand-over, hotplug, init (shell) | 3.2, 8 |
| `phase4-dms` | phase 4: methods beyond uqmi for `dms` | 5 |
| `phase4-nas` | phase 4: methods beyond uqmi for `nas` | 5 |
| `phase4-uim` | phase 4: methods beyond uqmi for `uim` | 5 |
| `phase4-sar` | phase 4: SAR (0x11) | 5 |
| `phase4-tmd` | phase 4: TMD (0x18) | 5 |
| `phase4-loc` | phase 4: LOC (0x10) and the `nmea` event | 5, 7 |
| `phase4-request` | phase 4: the raw `request` method | 4 |
| `phase5-events` | phase 5: `serving_system`, `signal`, `sms_new`, `subscribe_indications` | 7 |
| `phase6-pkg` | phase 6: packages that replace upstream uqmi, migration note, install check | 8 |

Read first: `docs/plan.md`, `docs/ubus-api.md`, `docs/status.md`, and
`docs/phase2-parallel.md` (the rules there hold here too, except where
this file says otherwise).

## Rules for every branch

1. Touch only the files your part owns (below). Everything else is a
   change to the base: ask the main thread to put it on `phase3-base`,
   then merge `phase3-base` into your branch.
2. Shared lines: these files are edited by several parts, one line per
   item, and nothing else in them. The main thread resolves the conflicts
   by keeping both sides.
   - `CMakeLists.txt`: nothing for LOC, SAR and TMD: since 0138d94 a
     service is built once `data/qmi-service-<svc>.json` exists, with
     `QMI_HAVE_<SVC>` defined, and `common/qmi-message.h` includes
     `qmi-message-<svc>.h` and, if present, `common/qmi-enums-<svc>.h`;
     `service_name()` in `uqmid/cmd_table.c` and
     `scripts/uqmi-commands.py` already know the three services;
   - `uqmi/commands.c`: the `#include "commands-<svc>.c"` lines;
   - `uqmi/commands.h`: the `__uqmi_<svc>_commands` entries of
     `__uqmi_commands` and the `#include "commands-<svc>.h"` lines;
   - `uqmid/CMakeLists.txt`: the source list;
   - `uqmid/ubus.c`: the method table of `uqmid.modem.<name>`
     (`UBUS_METHOD...` lines), and nothing else unless your part owns it;
   - `docs/hardware-test.md`: only lines under a heading
     "Phase N: `<branch>`" that you add at the end.
3. `docs/ubus-api.md`: change only the sections your part owns, first,
   then the code (same commit or before). New methods and fields only;
   never rename or remove.
4. The JSON of a uqmi command stays what upstream uqmi prints. New
   commands and methods are additions. A new uqmi command goes in
   `uqmi/commands-<svc>.c` (so the engine exports it as a method and the
   `uqmi` client gets the option); its statics are `UQMI_CMD_STATE`.
5. Every request has a timeout; uqmid spawns no processes and writes
   nothing to flash. No personal data: fixtures use made-up IMSI, ICCID,
   IMEI, MSISDN, cell ids and locations.
6. Licence: GPL-2.0-or-later compatible. libqmi JSON data files may be
   imported as data, with attribution (a line in the file's header comment
   and in `data/README` of where and which libqmi commit it came from);
   libqmi C code may not be copied.
7. No modem here: say "tested against the fake device", never that it
   works on hardware; add the hardware case to `docs/hardware-test.md`.
8. Commits: `uqmid: <area>: <change>` (or `uqmi:`, `tests:`, `docs:`),
   small, each with `Signed-off-by`. Never rewrite `phase3-base` or
   upstream history.
9. Tests run locally (no GitHub Actions): `cd tests &&
   UQMID_REQUIRE_ALL=1 python3 -m unittest discover` must pass before a
   branch is handed back. Golden tests compare strictly (member order,
   repeated names).

## Size and memory

At `phase3-base` (from `5c0991e`): stripped uqmid 261192 bytes native,
266533 bytes on aarch64 (SDK), 200168 on mipsel; idle anonymous memory
252 KB without libc. Budget: 307200 bytes and 300 KB. aarch64 is the
tight one: 40667 bytes left.

Each part gets a share of what is left, measured as the difference
between your branch and `phase3-base` on the same machine, with
`tests/test_budget.py -v` (it prints both numbers):

| branch | stripped uqmid, native | idle memory |
|---|---|---|
| `phase3-client` | +0 (the client is its own binary: at most 40 KB stripped, native) | +0 |
| `phase3-configure` | +3 KB | +1 KB |
| `phase3-proto` | +0 (shell only) | +0 |
| `phase4-dms` | +3 KB | +1 KB |
| `phase4-nas` | +5 KB | +2 KB |
| `phase4-uim` | +2 KB | +1 KB |
| `phase4-sar` | +3 KB | +1 KB |
| `phase4-tmd` | +3 KB | +1 KB |
| `phase4-loc` | +6 KB | +3 KB |
| `phase4-request` | +3 KB | +1 KB |
| `phase5-events` | +6 KB | +6 KB, with the default subscriptions on |
| `phase6-pkg` | +0 | +0 |
| reserve (main thread: merges, glue) | about 6 KB on aarch64 | about 31 KB |

Generated parsers count: import only the messages your methods use from a
libqmi file, not the whole service, because `data/gen-code.pl` emits code
for every message in the JSON.

Over your share:

1. Cut in your own files first: `const` tables, no duplicated strings,
   fewer generated messages, shared helpers instead of copies.
2. Still over: do not hand the branch back as done. Report to the main
   thread with both numbers and what you tried. The main thread frees room
   on `phase3-base` (it works on size reductions meanwhile: method and
   policy tables built at compile time, libubus's buffer after the object
   is added) or moves part of the reserve to you.
3. Dropping or shrinking a planned feature to fit is the owner's decision:
   the main thread asks the owner; never drop it on your own.

The SDK sizes (aarch64, mipsel) are checked by the main thread at each
merge. `tests/test_budget.py` must pass on every branch at every commit.

## The parts

### `phase3-client`: `uqmi` as a client of uqmid

Plan 3.4 and "The `uqmi` client" in `docs/ubus-api.md`. Build `uqmi` as a
small ubus client: `-d`, `-s`, `-t`, `-m` handled as documented, the rest
sent to the `uqmi` method, output printed exactly as uqmi did, exit codes
as documented. It must not link `uqmi/dev.c`, `common/mbim.c` or the
command handlers, and must never open the device.

Owns: `uqmi/uqmi.c`, `uqmi/uqmi.h`, new `uqmi/client*.c`,
`uqmi/CMakeLists.txt` (the `uqmi` target; uqmid's use of
`uqmi/commands.c` stays as it is), `tests/test_client.py` (new);
in `docs/ubus-api.md`: "The `uqmi` client".

Tests: every golden test file runs its command lines again through the
client (the client's stdout, stderr and exit code against upstream uqmi;
add a helper to `tests/golden.py` only through the base); the refused
commands print the documented texts; uqmid not running gives `Failed to
connect to uqmid` and exit 2; an unknown `-d` gives `Failed to open
device` and exit 2; a check that the client never opens the device path
(run it under `strace -f -e trace=open,openat` if available, else check
the binary's undefined symbols and that the device file's atime does not
change).

### `phase3-configure`: the remaining `configure` options

`docs/ubus-api.md`, `configure`: `v6apn`, `auth`, `profile`, `v6profile`,
`modes`, `plmn`, `timeout` are accepted and ignored today. Make uqmid use
them: the APN, auth and profile of each bearer at start network, the
network modes and PLMN before registration, the registration timeout
before `failed`. The names and meanings are fixed in the doc already; a
change to them goes through the base because `phase3-proto` relies on
them.

Owns: the `configure` handler and its policy in `uqmid/ubus.c`, the
configuration fields in `uqmid/modem.h` and `uqmid/modem.c`, the places
in `uqmid/modem_fsm.c` and `uqmid/modem_tx.c` that apply them,
`tests/test_configure.py` (new); in `docs/ubus-api.md`: `configure`,
`up`, `down`.

Tests: each option on the fake device, by the requests uqmid sends
(start network TLVs, system selection, PLMN), IPv4, IPv6 and IPv4v6, the
timeout reaching `failed`, values cleared with an empty string.

### `phase3-proto`: `proto uqmid` and the `qmi.sh` hand-over

Plan 3.2 and 8: `proto uqmid` with every `proto qmi` UCI option (apn,
auth, username, password, pincode, pdptype, profile, v6apn, v6profile,
delay, modes, autoconnect, plmn, timeout, mtu, ...), passed to
`configure` under the names `docs/ubus-api.md` fixes, and a `qmi.sh`
that hands `proto qmi` interfaces to uqmid with the same behaviour (it
may source `uqmid.sh` and register the same handlers as `qmi`). Close the
four TODOs in `uqmid.proto.sh` (docs/status.md, TODO list). Shell only:
the daemon side of the options is `phase3-configure`.

Owns: `uqmid/uqmid.proto.sh`, `uqmid/qmi.proto.sh` (new: the hand-over,
installed as `/lib/netifd/proto/qmi.sh`), `uqmid/uqmid.hotplug.sh`,
`uqmid/uqmid.init.sh`, `tests/test_proto.py` (new), `tests/netifd/`
(new: a shim with `proto_init_update` and friends that records what the
script did and the ubus calls it made); new `docs/proto.md`.

Tests: old `proto qmi` configs (each option) come up through uqmid on
the fake device, IPv4, IPv6 and IPv4v6, checked by the `configure` and
`up` calls and the interface data the script hands to netifd; teardown;
a wrong PIN; `delay`; the hand-over never runs uqmi against the device.

### `phase4-dms`, `phase4-nas`, `phase4-uim`: methods beyond uqmi

"Methods beyond uqmi" in `docs/ubus-api.md`, one branch per service:

- `phase4-dms`: `dms_get_ids`, `dms_get_model`, `dms_get_revision`,
  `dms_get_manufacturer`;
- `phase4-nas`: `nas_get_home_network`, `nas_get_operator_name`,
  `nas_get_rf_band_info`, `nas_get_system_selection`, the new arguments of
  `nas_set_system_selection` (`band_preference`, `lte_bands`);
- `phase4-uim`: `uim_read_transparent`.

The messages are already in `data/`. Fix the field lists in the doc
first. Each is a new uqmi command (rule 4).

Owns, for service `<svc>`: `uqmi/commands-<svc>.c`,
`uqmi/commands-<svc>.h`, `tests/test_methods_<svc>.py` (new),
`tests/fixtures/methods/<svc>.json` (new), `tests/fake/<svc>.py` (exists
for dms and nas; a new one for uim); in `docs/ubus-api.md`: the
`<svc>_*` rows of "Methods beyond uqmi" and the service note of `<svc>`.

Tests: no reference has these, so each method is checked against
expected JSON built from fixtures, plus the request TLVs sent; existing
golden tests must still pass unchanged.

### `phase4-sar`: SAR

SAR (0x11): `sar_get_state`, `sar_set_state`, from libqmi's
`qmi-service-sar.json` (only those messages). libqmi's repository on
gitlab.freedesktop.org is not reachable from this environment yet: the
branch can start with the doc rows, the fake device module and the tests;
the import waits until the owner allows that host (the main thread tells
you).

Owns: `data/qmi-service-sar.json` (new), its line in `data/README`,
`uqmi/commands-sar.*` (new), `tests/test_methods_sar.py`,
`tests/fake/sar.py` (new); shared lines per rule 2; in
`docs/ubus-api.md`: the `sar_*` rows and a new service note `sar`.

### `phase4-tmd`: TMD

TMD (0x18): `tmd_get_devices` (0x0020), `tmd_get_level` (0x0022, request
TLV 0x01 device id; reply TLV 0x10 level, 0x11 mitigation). Not in
libqmi: write the JSON by hand in uqmi's data format, with a comment that
says where the ids come from (the plan). Can start now.

Owns: `data/qmi-service-tmd.json` (new), its line in `data/README`,
`uqmi/commands-tmd.*` (new), `tests/test_methods_tmd.py`,
`tests/fake/tmd.py` (new); shared lines per rule 2; in
`docs/ubus-api.md`: the `tmd_*` rows and a new service note `tmd`.

### `phase4-loc`: LOC and the `nmea` event

LOC (0x10): `loc_start` (`interval_ms`), `loc_stop`, from libqmi's
`qmi-service-loc.json` (only the messages used). NMEA indications become
the `nmea` event with `uqmid_ubus_modem_event(modem, "nmea", fields)`
(`uqmid/ubus.h`, on `phase3-base`): the event is sent while LOC is
started. Decide and document which client registers for the
indications (it must stay registered after the method's run ends, so it
is uqmid's main LOC client, not a client of the run). Waits for the same
host as SAR; until then, write the doc sections and the fake device
module.

Owns: `data/qmi-service-loc.json` (new), its line in `data/README`,
`uqmi/commands-loc.*` (new), `uqmid/loc.c`, `uqmid/loc.h` (new: the
indication side), `tests/test_methods_loc.py`, `tests/fake/loc.py` (new);
shared lines per rule 2; in `docs/ubus-api.md`: the `loc_*` rows, the
`nmea` row of "Events", a new service note `loc`.

`subscribe_indications` for `nmea` is joined to this by the main thread
after both `phase4-loc` and `phase5-events` are merged.

### `phase4-request`: the raw `request` method

The `request` section of `docs/ubus-api.md`: one raw message on uqmid's
client of the service, TLVs in and out as hex, the result and error
numbers in the reply, the refused messages, the timeout. Reuse the
engine's queue (`uqmid/cmd.c`) so a raw request never runs in the middle
of a uqmi run; add the hook you need to the engine through the base.

Owns: `uqmid/request.c`, `uqmid/request.h` (new), `tests/test_request.py`
(new); shared lines per rule 2; in `docs/ubus-api.md`: `request`.

Tests: a DMS and a NAS request with replies from fixtures, a QMI error
reply (not a ubus error), every refused CTL and WDS message, a timeout,
bad hex, a TLV over the message size, a service the modem lacks.

### `phase5-events`: events and subscriptions

Plan 7 and "Events" in `docs/ubus-api.md`: `serving_system` (always),
`signal` (subscription, with thresholds), `sms_new` (subscription),
`subscribe_indications` and `unsubscribe_indications` (counted per call,
indications turned off in the modem when the last subscriber leaves).
The modem FSM's "register NAS indications" TODO is yours. `netsearch`
may stop polling once `serving_system` indications arrive. `nmea`:
answer `NOT_SUPPORTED` until the main thread joins it (see
`phase4-loc`).

Owns: `uqmid/events.c`, `uqmid/events.h` (new), the indication
registration in `uqmid/modem_fsm.c` and `uqmid/services.c`,
`tests/test_events.py` (new); shared lines per rule 2; in
`docs/ubus-api.md`: "Events" (except the `nmea` row) and
`subscribe_indications`. Use `uqmid_ubus_modem_event()` to send.

Tests: each event from an indication of the fake device (`{"cmd":
"indicate", ...}`), field lists as documented, subscription counting,
indications off after the last unsubscribe (check the requests sent),
events after the modem vanishes and returns, and the idle memory with the
default subscriptions in `tests/test_budget.py` terms.

### `phase6-pkg`: packages that replace upstream uqmi

Plan 8. Two packages from this source:

| package | files |
|---|---|
| `uqmid` | `/usr/sbin/uqmid`, `/lib/netifd/proto/uqmid.sh` (from `uqmid/uqmid.proto.sh`), `/etc/hotplug.d/usb/` entry (from `uqmid/uqmid.hotplug.sh`), `/etc/init.d/uqmid` (from `uqmid/uqmid.init.sh`) |
| `uqmi` | `/sbin/uqmi` (the client), `/lib/netifd/proto/qmi.sh` (from `uqmid/qmi.proto.sh`); depends on `uqmid`; replaces upstream `uqmi` (higher version, or `PROVIDES`/`CONFLICTS`, whichever both opkg and apk accept) |

Dependencies: libubus, libubox, libblobmsg-json, libjson-c, libtalloc.
Upstream uqmi's package installs `/sbin/uqmi` and
`/lib/netifd/proto/qmi.sh`; check its Makefile in the SDK's feeds.

Can start now: nothing in it waits for code from other branches; only
the final install check needs the phase 3 files.

Owns: `openwrt/` (both Makefiles), `scripts/build-sdk.sh`,
`scripts/check-package-size.sh`, `scripts/check-install.sh` (new: install
the built packages into an OpenWrt rootfs from downloads.openwrt.org, or
an `opkg`/`apk` dry run, over an image that has upstream uqmi, and check
the file list and that upstream uqmi's files are replaced),
`docs/migration.md` (new: what changes for users, how to go back to
upstream uqmi). The files from `phase3-client` and `phase3-proto` arrive
with their merges; until then build with what `phase3-base` has and
mark the missing files in the check. The main thread runs the final
install check after phase 3 is merged.

Targets: aarch64_generic and mipsel_24kc with the SDKs already in
`/home/claude/sdk` (OpenWrt 24.10.8), and x86_64 natively.

## Handing a branch back

Push the branch to the fork, then tell the main thread: the branch, the
last commit, `Ran N tests ... OK`, the size and memory numbers against
`phase3-base`, what you decided and wrote down, and the hardware cases
added. The main thread merges `phase3-base` into the branch if needed,
runs the whole suite and the SDK builds, and merges.
