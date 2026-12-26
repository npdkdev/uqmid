# uqmid continuation: status

What is done, what was decided and what is left, phase by phase (see
`docs/plan.md`). Everything here was tested against the fake QMI device
(`tests/fakeqmi.py`), never on a modem; the cases for the owner's router
are in `docs/hardware-test.md`.

## How "green CI" is run

GitHub Actions is not used (the owner's account has no Actions). All builds
and tests run locally, and their results are reported here and in the
task thread. The workflow file from phase 0, `.github/workflows/ci.yml`, was
removed.

Native build and tests (x86_64, Debian, Python 3.13):

```
scripts/build-deps.sh                 # libubox, ubus, talloc into .deps/install
cmake -S . -B build -DBUILD_UQMID=ON -DCMAKE_PREFIX_PATH=$PWD/.deps/install
cmake --build build
tests/build-reference.sh              # upstream uqmi 7914da4, test tree only
cd tests && UQMID_REQUIRE_ALL=1 python3 -m unittest discover
```

From a machine that cannot run them (macOS), the same tests on a Linux
machine over ssh:

```
scripts/test-builder.sh               # the whole suite on BUILDER (root@opi)
scripts/test-builder.sh test_wdm      # python3 -m unittest arguments
```

OpenWrt SDK 24.10.8, `armsr/armv8` (aarch64_generic) and `ramips/mt7621`
(mipsel_24kc), from downloads.openwrt.org, checked against `sha256sums`:

```
scripts/build-sdk.sh <sdk dir>        # once: feeds and the uqmid src-link
make -C <sdk dir> package/uqmid/clean package/uqmid/compile -j4
scripts/check-package-size.sh uqmid usr/sbin/uqmid 307200 <sdk dir>/bin
```

### Results at the end of phase 1

| check | result |
|---|---|
| native build | no warnings |
| tests | 42 run, 42 pass (163 s) |
| stripped uqmid, native | 130752 bytes (budget 307200) |
| anon memory, idle | 196 KB without libc, 236 KB total (budget 300 KB) |
| SDK aarch64_generic, commit 6cc012f | rc 0; /usr/sbin/uqmid 132435 bytes; ipk 48577 bytes |
| SDK mipsel_24kc, commit 6cc012f | rc 0; /usr/sbin/uqmid 131784 bytes; ipk 35831 bytes |

## Phase 0: done

Build (native and SDK), the fake device, `docs/ubus-api.md`, the upstream
uqmi reference in `tests/reference/` (built in the test tree only, never
installed) and the size and memory budget test.

The plan counts 98 uqmi commands; `scripts/uqmi-commands.py` reads 97
command options from the uqmi 7914da4 command tables. The difference looks
like a counting difference in the plan; the API document follows the
command table.

Commits carry `Signed-off-by: Claude <noreply@anthropic.com>`. Before
offering them to OpenWrt the owner has to sign them off as the submitter
(DCO): `git rebase --signoff` on a copy, or a sign-off on the series.

## Phase 1: done

Lifecycle hardening from section 6 of the plan, with tests in
`tests/test_lifecycle.py`, `tests/test_requests.py` and
`tests/test_session.py`.

| plan item | state |
|---|---|
| 1 device disappears | `gone` state, fd closed, all client ids dropped, event, new CTL sync when the node is back |
| 2 modem stops answering | 5 s timeout on every request; 3 timeouts on one service → resync; failed resync → `unresponsive`, retried every 30 s |
| 3 no orphans | uqmid spawns no process; the restart method does nothing |
| 4 SIM hot swap | one slot power cycle for an absent, broken or illegal card; card status indication; `up` checks again |
| 5 dual stack | one WDS client per family, IP family set before start network |
| 6 data format | raw-ip only (see decisions) |
| 7 reconnect | backoff 1, 2, 4 … 64 s while `autoconnect` is on |
| 8 TODO/FIXME | all in `uqmid/*.c` and `*.h` closed (list below); the `uqmid.proto.sh` ones closed by `phase3-proto` |

### Decisions

- `configure` only stores values; `up` and `down` start and stop the
  session; `up` is remembered for reconnects (docs/ubus-api.md).
- The modem goes `live` when one family of a dual stack session is up; the
  other family is named in `last_error`. (netifd `qmi.sh` fails the whole
  ifup in that case.) A drop of either family restarts both.
- The upstream resend timer after CALL_FAILED was replaced by the reconnect
  backoff.
- The PIN is entered once and only with 2 or more tries left; the PUK the
  same. A new PIN or PUK from `configure` retries a SIM that waits for one.
- PIN and PUK requests use the card slot 1 session, as `uqmi
  --uim-verify-pin1` does, which `qmi.sh` relies on in the field. Unblock
  PIN lacked the session TLV.
- Upstream treats a verify or unblock answer with sw1 0x63 as success (in
  ISO 7816 it means a wrong PIN with tries left). Left as it is: both paths
  read the card status again, so the SIM state comes out right.
- SIM power cycle: off, 3 s, on, 5 s, read again, once per check (the
  timings of `qmi.sh`). The SIM reason (`No SIM`, `SIM error`, `PIN
  required`, `PUK required`) is `last_error` only while the modem waits in
  `wait_uim`.
- A SIM that leaves READY while the session is up is read again and
  reported in the `sim` event; the session itself is left to the network
  (it drops, and the reconnect then waits). Restarting the modem on a SIM
  change can be added if the hardware test shows it is needed.
- Data format: raw-ip without aggregation. `qmi.sh` in OpenWrt 24.10 sets
  802.3 or falls back to raw-ip and never sets QMAP, so QMAP (and the WDA
  endpoint TLV it needs) is not done. `status` reports `data_format`
  `raw-ip` and `mux_id` 0.
- A modem without a 3GPP profile fails with `Modem has no 3GPP profile`;
  uqmid does not create one (`qmi.sh` does not either). The first 3GPP
  profile is modified and named in start network, so it need not be the
  default.
- An error while setting up the network interface or the data format puts
  the modem in `failed` with the reason (it hung before). When the current
  settings can't be read the session is treated as lost and started again.
- `add_modem` with driver `mbim` returns NOT_SUPPORTED (it was accepted and
  then opened as plain QMI). QMI over MBIM is left for later.
- The `serving_system` event is phase 5 (events); `netsearch` polls the
  serving system every 5 s.
- configure options `v6apn`, `auth`, `profile`, `v6profile`, `modes`,
  `plmn`, `timeout` come with `proto uqmid` in phase 3.

### TODO/FIXME list

| where | decision |
|---|---|
| modem_fsm: no manufacturer / model / revision / ids | not needed to connect; dump shows them empty |
| modem_fsm: check the mode after set operating mode | POWERON reads the mode back |
| modem_fsm: extended profile error | go on; start network reports the error |
| modem_fsm: dual stack | done (one client per family) |
| modem_fsm: create a profile | not done, see decisions |
| modem_fsm: default profile | not needed, the index is named |
| modem_fsm: force search failure timer | NETSEARCH asks again in 5 s |
| modem_fsm: register NAS indications | phase 5 |
| modem_fsm: current settings failure | reconnect |
| modem_tx: QMAP, USB endpoint | not used, see decisions |
| modem_tx: PIN session type | card slot 1 |
| modem.h: ICCID length | up to 20 digits |
| sim_fsm: ICCID with an odd number of digits | fixed: all digits decoded, F padding removed (only half the digits were decoded, and every ICCID was treated as undecodable) |
| sim_fsm: USIM first | first known application, as uqmi reports it |
| sim_fsm: card result without IMSI | dropped; an empty read fails the IMSI step |
| sim_fsm: default case | every SIM state is handled |
| sim_fsm: deregister indications | releasing the client ends them |
| sim_fsm: commented-out DMS code | removed |
| modem.c: closing callback | kept where it is, comment says why |
| ubus.c: restart, opmode string, sim enums, object names | closed with comments; strings come with the parity methods |
| logging.h | levels: info and debug on stdout, notice and up on stderr; debug only with `-d` (see "Fixes of the first hardware test") |
| uqmid.proto.sh (4 TODOs) | closed: the handler was rewritten in `phase3-proto`; no TODO left in either proto script |

## Phase 2: done (merged on 2026-12-11), split for parallel work

uqmi parity over ubus: one `<service>_<command>` method per uqmi command
with the same JSON as `uqmi -s`, plus the `uqmi` method for whole command
lines, with golden tests against upstream uqmi on the fake device. The work
is split by service so several sessions can work at once (the owner asked
for this on 2026-12-11):

- `phase2-base`: the shared command engine, the golden test harness, the
  fixture layout and the method pattern, with CTL and WDA done as the
  worked example. Kept by the main thread, which also merges the service
  branches.
- `phase2-dms`, `phase2-nas`, `phase2-uim`, `phase2-wds`, `phase2-wms`: one
  branch each, from `phase2-base`.

The rules for those branches (which files each may touch, one subsection of
`docs/ubus-api.md` per service, test command, how to add a golden test) are
in `docs/phase2-parallel.md`.

### Done on phase2-base

| part | where |
|---|---|
| command engine: runs uqmi's own handlers inside uqmid, one run at a time, queue of 32, per-run timeout, state reset | `uqmid/cmd.c`, `uqmid/cmd_table.c`, `uqmid/cmd_table.h` |
| every uqmi command as a method (91 methods) and the `uqmi` method | `uqmid/cmd.c`, `uqmid/ubus.c` |
| uqmi's runner moved out of `commands.c` so uqmid can link the handlers | `uqmi/run.c` |
| handler statics tagged `UQMI_CMD_STATE`, checked by a test | `uqmi/commands*.c`, `tests/test_cmd_state.py` |
| golden harness | `tests/golden.py` |
| fake device service modules | `tests/fake/`, `tests/fakeqmi.py` |
| ctl and wda golden tests, engine tests | `tests/test_golden_ctl.py`, `tests/test_golden_wda.py`, `tests/test_cmd_engine.py` |

### Decisions

- **uqmi's handlers are reused, not rewritten.** uqmid links
  `uqmi/commands.c` (which includes every `commands-*.c`) and calls each
  command's prepare and callback functions, so the JSON is uqmi's by
  construction. The golden tests check it anyway. uqmid's own `struct
  qmi_dev` and `struct qmi_request` clash with uqmi's, so the uqmi side is
  compiled in its own files and talks to the engine through
  `uqmid/cmd_table.h`, which has no types of either side.
- **One run at a time, for all modems.** The handlers keep option values in
  statics. Running them one after the other and restoring the statics
  before each run (a copy of the `uqmi_cmd_state` section) gives every call
  a fresh start, like a new uqmi process. Runs are short (one or a few QMI
  requests), so the queue costs little; it is capped at 32 waiting runs.
- **Handler output on stderr** is captured (`uqmid/cmd_compat.h` maps
  `fprintf` in the handlers) and returned as `stderr` in the `uqmi` reply.
- **getopt errors** come back as `usage` with no output; the client prints
  them and the usage text and exits 1 as uqmi did. Texts:
  `unrecognized option '<arg>'`, `option '<arg>' requires an argument`.
- **Fake device service modules** (`tests/fake/<svc>.py`): behaviour with
  state lives in one file per service, so the service branches never edit
  `fakeqmi.py`. The WDA answer moved out of `default-modem.json` into
  `tests/fake/wda.py`; the phase 1 tests pass with it.
- **Commands that change their client get a client of their own.**
  `--set-ip-family`, `--bind-mux` and `--reset-wds` changed
  only uqmi's own client, which went away when uqmi exited. Sent on
  uqmid's main WDS client the change would stay (found by the wds worker).
  A run with one of them now allocates a WDS client for that run and
  releases it at the end (`own_client` in `uqmid/cmd_table.c`). The dms
  and uim workers added `--reset-dms` and `--uim-channel-open` (a logical
  channel belongs to the client that opened it; not checked on a modem,
  case in docs/hardware-test.md from the uim branch).
- **Message buffers that do not abort** (suggested by the dms and nas
  workers). `common/qmi-message.c` aborted when a request or an answer
  did not fit its 2048 byte buffer, and copied strings and TLVs without a
  bound. In uqmi that ended one process; in uqmid it would end the daemon.
  uqmid now clears `qmi_alloc_abort`: the buffer functions return NULL
  and set a flag, the generated parsers treat NULL as a bad TLV, a TLV
  past the end of the request buffer (4096 bytes) is left out, and the
  engine fails the step: `"Invalid argument"` before sending,
  `"Answer too large"` for an answer. The uqmi binary still aborts, with
  the old message. A first version limited each argument to 1024 bytes
  and a call to 1536; that refused 2048 digit APDUs, which uqmi takes, so
  the only argument limit left is 4096 bytes per argument against huge
  ubus calls. One byte length fields (PIN, APN, ...) are checked per
  service. Checked with ASan and UBSan on the engine, dms and uim tests.
- **Client id requests wait as long as the request that needs them**
  (found by the nas worker). The CTL request for a client id had the
  default 5 s timeout, so a modem slower than that to give a client id
  failed a network scan that may take 30 s. It now takes the timeout of
  the request that asked for it; uqmi waited without a limit.
- **Upstream bug fixed: `--wda-set-data-format <unknown>`** sent an
  uninitialized link layer protocol. It is now initialized to "unknown", so
  uqmi's own check refuses it with its own text. Not golden-tested, because
  the reference's behaviour is undefined.

### Size and memory after the engine

| check | phase 1 | phase2-base |
|---|---|---|
| stripped uqmid, native | 130752 bytes | 257064 bytes (budget 307200) |
| anon memory, idle, one modem | 196 KB without libc | 252 KB without libc (budget 300 KB) |
| SDK aarch64_generic, /usr/sbin/uqmid | 132435 bytes (ipk 48577) | 266525 bytes (ipk 87272), commit e9d1507, rc 0 |
| SDK mipsel_24kc, /usr/sbin/uqmid | 131784 bytes (ipk 35831) | 200168 bytes (ipk 65037), commit e9d1507, rc 0 |

All uqmi handlers and the qmigen parsers they use are now linked in. Of the
56 KB more memory, about 25 KB is heap (the signature blob libubus builds
for an object type with 100 methods, about 11 KB; the method and policy
tables, about 11 KB; the state copy, 3 KB) and the rest relocated tables of
the handlers. The headroom left for phases 4 and 5 is small: about 48 KB of
memory, and of the binary 49 KB on x86_64, 40 KB on aarch64 and 105 KB on
mipsel. To check on the SDK builds and, if it
gets tight, to reduce: build the policy tables at compile time, release
libubus's buffer after the object is added, keep the method tables `const`.
Measured on the build host; the router numbers come from
`docs/hardware-test.md` (case 12).

### Merged service branches

| branch | commit | what it found and fixed |
|---|---|---|
| `phase2-dms` | e7831f0 | PIN, PUK and new PIN over 255 bytes refused; radio interfaces with no name print "unknown" (uqmi crashed) |
| `phase2-uim` | 5347bfb | golden tests for every uim command; logical channels on a client of their own |
| `phase2-wds` | 9654a27 | the IP family, mux binding and reset ran on uqmid's main client; profile fields the modem leaves out are left out |
| `phase2-wms` | e4b2c95 | PDU over-reads in `commands-wms.c` (checked with ASan) |
| `phase2-nas` | acda273 | values outside uqmi's name tables print "unknown" (uqmi read past the table); asked for the strict golden compare and found the client id timeout, both now on the base |

Whole suite after the merges: 293 tests OK (2026-12-11, `5c0991e`).
SDK at `5c0991e`: aarch64 266533 bytes (ipk 88462), mipsel 200168 bytes
(ipk 65914), both rc 0. Native 261192 bytes, idle 252 KB without libc.

Kept as uqmi does, on purpose: a 7-bit SMS text of 7, 15, 23, ... septets
ends in an extra "@" (uqmi's decoder; found by the wms worker, documented
in the `wms` service note).

Follow-ups: the WDS APN, username and password have one-byte lengths in
some messages; strings over 255 bytes there are not checked yet (to do
with `phase3-configure`).

## Phases 3 to 6: done (merged on 2026-12-11), in parallel

The owner asked on 2026-12-11 to run phases 3 to 6 at the same time with
as many workers as there are parts. `phase3-base` (from `phase2-base`)
is kept by the main thread; the parts, the files each owns, the size and
memory shares and what happens when a branch goes over are in
`docs/phase3-parallel.md`. Phase 6 starts at once too: only its final
install check waits for the phase 3 files. SAR and LOC need libqmi's
JSON from gitlab.freedesktop.org, which this environment can't reach
yet; the owner was asked to allow it.

On `phase3-base` since the workers started:

- 295dda2: the per-service method policy table had room for 7 services,
  all used by phase 2; an 8th (SAR, LOC or TMD) would have made uqmid
  fail at start. Now 15.
- 11da6af: built without unwind tables (`-fno-asynchronous-unwind-tables
  -fno-unwind-tables`). uqmid is plain C with no exceptions or
  backtraces, so `.eh_frame` was never read. That is about 28 KB of
  aarch64 code (`.eh_frame` and `.eh_frame_hdr`); mipsel is unchanged
  (OpenWrt already builds it that way); native 261192 to 228424 bytes.
  Correction: the drop of the aarch64 file from 266533 to 200997 bytes
  that I first wrote here was mostly padding, not code. The aarch64
  linker puts the writable segment on a 64 KB page, so the file size
  jumps by up to 64 KB of zeros when the code crosses a page boundary;
  after the phase 3 and 4 merges the file is back at 266709 bytes with
  201677 bytes loaded. `scripts/check-package-size.sh` now prints the
  loaded size (the sum of the ELF load segments) beside the file size.
  The budget is still checked on the file size, which is the stricter
  number; the zeros compress to almost nothing in the image. The part
  shares in `docs/phase3-parallel.md` are unchanged; the gain is
  reserve.
- 0138d94: LOC, SAR and TMD come in when their data file does (see rule
  2 in `docs/phase3-parallel.md`), asked for by the loc and tmd workers.

Merged part branches:

| Branch | What | Tests | Stripped uqmid aarch64 / mipsel |
|---|---|---|---|
| `phase4-uim` | `uim_read_transparent` with `--uim-file-path` | 307 OK | 201013 / 200200 (+16 / +32) |
| `phase4-tmd` | TMD (0x18) by hand: `tmd_get_devices`, `tmd_get_level` | 322 OK | 201013 / 200200 (no change at page size) |
| `phase4-request` | raw `request` method, queued with the uqmi runs; size accepted by the owner (about 4.7 KB, share 3 KB) | 337 OK | 201061 / 200216 |
| `phase3-configure` | every `proto qmi` option in `configure`, used at up; first 3GPP profile (was the last) | merged with events and dms | see below |
| `phase5-events` | `serving_system`, `signal`, `sms_new` events, `subscribe_indications` | merged with dms | see below |
| `phase4-dms` | `dms_get_ids`, `dms_get_model`, `dms_get_revision`, `dms_get_manufacturer` | 405 OK | 266709 (201677 loaded) / 200280 (153116 loaded) |
| `phase3-proto` | `proto uqmid` on the ubus API, `qmi.sh` hand-over, hotplug, init before netifd | 444 OK | unchanged |
| `phase6-pkg` | `uqmid` and `uqmi` packages replacing upstream uqmi, `scripts/check-install.sh`, `docs/migration.md` | static install check: 0 failed, client missing | uqmi ipk 47680 (aarch64) |
| `phase4-loc` | LOC from libqmi 1cad4859 (part): `loc_start`, `loc_stop`, `nmea` event | merged with sar | see below |
| `phase4-sar` | SAR from libqmi 1cad4859: `sar_get_state`, `sar_set_state` | 470 OK | 266717 (205069 loaded) / 200280 (155740 loaded) |
| `phase4-nas` | home network, operator name, RF band info, system selection; size kept by the owner | 503 OK with the nmea glue | 266717 (211973 loaded) / 200280 (161144 loaded) |
| `phase3-client` | `uqmi` as a ubus client of uqmid; data-session commands refused with the documented error; fails without uqmid and never opens the device | 765 OK (after the fixes below) | uqmi client 35024 bytes native (budget 40960); uqmi ipk 9547 (aarch64) |

The `nmea` glue (main thread, after loc and events): `subscribe_indications`
takes `nmea` like the always-sent events and changes nothing; the events
follow `loc_start` and `loc_stop`. Decision: a subscription does not start
GNSS, because that would power the receiver without an explicit
`loc_start`.

After the configure, events and dms merges the aarch64 code crossed a
64 KB page, so the file is back at 266709 bytes (see the 11da6af note);
the loaded size grew by about 0.6 KB.

Fixes on `phase3-base` after the last merges:

- **add_modem crashed on a name with "/"** (found by the client worker).
  The name became part of an osmocom FSM instance id, which refuses
  `/`, `.`, spaces and other characters; the FSM allocation returned
  NULL and uqmid used it. `add_modem` now refuses a name that is empty,
  longer than 64 characters or not a valid osmocom identifier with
  `INVALID_ARGUMENT` (and a duplicate name with `INVALID_ARGUMENT`, which
  was `UNKNOWN_ERROR`), and frees what it allocated when an FSM can't be
  made. `tests/test_lifecycle.py` `test_bad_names`; without the fix it
  fails 7 times.
- **`uqmi/dev.c` and `uqmi/run.c` removed.** Nothing builds them since the
  client: uqmi talks only to ubus, and uqmid has its own runner.

### Final results of phases 3 to 6 (2026-12-11)

| check | result |
|---|---|
| whole suite, `UQMID_REQUIRE_ALL=1` | 765 tests OK (726 s) |
| stripped uqmid, native | 261384 bytes (budget 307200) |
| stripped uqmi client, native | 35024 bytes (budget 40960) |
| anon memory, idle | 256 KB without libc (296 KB total), budget 300 KB |
| anon memory, live, default events | 260 KB without libc |
| anon memory, live, signal and sms_new subscribed | 260 KB without libc |
| SDK aarch64_generic | rc 0; /usr/sbin/uqmid 266717 bytes, 212069 loaded; uqmid ipk 94920, uqmi ipk 9547 |
| SDK mipsel_24kc | rc 0; /usr/sbin/uqmid 200280 bytes, 161208 loaded; uqmid ipk 80298, uqmi ipk 9137 |
| static install check, both SDKs | 0 failed, 0 missing |

All of this is tested against the fake device only. The cases for a real
modem are in `docs/hardware-test.md`.

5G NR band preference in `nas` system selection, left open by the nas
worker, is done on `nas-nr5g-bands` (below).

### `nas-nr5g-bands`: 5G NR band preference (2026-12-11)

The NR5G SA and NSA band TLVs of libqmi's "set/get system selection
preference" were already in `data/qmi-service-nas.json` (set 0x2f and
0x30, get 0x2c and 0x2d, 8 x 64 bit each, bands n1 to n512); only the
commands were missing.

- uqmi options `--nr5g-sa-bands <list>` and `--nr5g-nsa-bands <list>`,
  ubus arguments `nr5g_sa_bands` and `nr5g_nsa_bands` of
  `nas_set_system_selection` and `nas_set_plmn`, sent in the same request
  as the other selections; error `Invalid NR5G band`. One list sets one
  mode only; a lock for both SA and NSA takes both.
- `nas_get_system_selection` adds `nr5g_sa_band_preference` and
  `nr5g_nsa_band_preference` (band numbers), each left out when the modem
  does not send it.
- The LTE and NR band lists share one parser; LTE behaves as before.
- The fake device keeps both NR masks; it starts as a modem without 5G NR
  (both left out), so the earlier tests see the same replies.
- Hardware case 7 of `phase4-nas` in `docs/hardware-test.md`.

| check | result |
|---|---|
| whole suite, `UQMID_REQUIRE_ALL=1` | 770 tests OK (722 s) |
| stripped uqmid, native | 261384 bytes, as master (text +876, data +192, bss +96 bytes) |
| stripped uqmi client, native | 35024 bytes, as master |
| anon memory, idle | 260 KB without libc (300 KB total); master in the same container 252 to 256 KB; budget 300 KB without libc |
| anon memory, live, default events and subscribed | 264 KB without libc |
| SDK aarch64_generic | rc 0; /usr/sbin/uqmid 266717 bytes, 212677 loaded (+608); uqmid ipk 95163, uqmi ipk 9587 |
| SDK mipsel_24kc | rc 0; /usr/sbin/uqmid 200280 bytes, 161656 loaded (+448); uqmid ipk 80487, uqmi ipk 9194 |

Still open: the hardware tests (`docs/hardware-test.md`), which need a
modem.

### Router build: ImmortalWrt 25.12.2, rockchip/armv8 (2026-12-12)

The packages for the owner's router (MangoPi M28C, Dell DW5821E):
ImmortalWrt 25.12.2 (`r38135-0c4cd0f9920a`), `rockchip/armv8`, package arch
`aarch64_generic`, apk. Built from `7a15239` with
`immortalwrt-sdk-25.12.2-rockchip-armv8_gcc-14.3.0_musl.Linux-x86_64.tar.zst`
(sha256 `732a18e11ccc2ad603762856d14e1b40f8d0b9bb217c288e7c159b639be30a98`,
as in the release's `sha256sums`).

- `scripts/build-sdk.sh` needed no change: ImmortalWrt's
  `feeds.conf.default` names its feeds `base` (`--root=package`) and
  `packages` too (immortalwrt/immortalwrt `4fc16f29`, immortalwrt/packages
  `84bd8638`). The SDK's host needs `rsync` and GNU `awk`.
- `scripts/check-install.sh --static` now reads `.apk` files as well (with
  `$APK` or `apk`, as `check-package-size.sh`); before, it took `.ipk` only.
- The dependencies are the router's: `libubox20260213`,
  `libblobmsg-json20260213`, `libubus20251202`, `libjson-c5`, plus
  `libtalloc` (2.4.2-r1 in the 25.12.2 feed; `apk update` first).

| check | result |
|---|---|
| `uqmid-2026.12.11-r1.apk` | 100460 bytes, sha256 `df016ed089cfd465c2ea9588dfd795fa81a930544643db0955d72ac28a29ae7d` |
| `uqmi-2026.12.11-r1.apk` | 9326 bytes, sha256 `163785acabb8cc3f75765611c8a7f5a168406e46d0a7c20d14a9dfe21d5e360a` |
| `check-package-size.sh uqmid usr/sbin/uqmid 307200` | rc 0; 233949 bytes, 230061 loaded |
| `check-package-size.sh uqmi sbin/uqmi 40960` | rc 0; 28635 bytes, 24787 loaded |
| `check-install.sh --static` | 9 pass, 0 fail |
| dependencies against the 25.12.2 feed indexes (base, packages, target, kmods) | all present; the feed's `uqmi` is `2025.07.30~7914da43-r2`, lower than ours |
| `check-install.sh` on a rootfs | not run: ImmortalWrt publishes no rootfs tarball for `rockchip/armv8`, and the chroot check needs x86_64 packages |

Release `v2026.12.11-immortalwrt-25.12.2`: the cloud session that built
the packages may not create GitHub releases (HTTP 403, "not permitted for
this session type"). The two `.apk` files, `SHA256SUMS` and the release
notes are in `release/v2026.12.11-immortalwrt-25.12.2/` on branch
`claude/friendly-hamilton-eq3fcs`; the release is made from there (see
`README` in that directory) and will be at
https://github.com/npdkdev/uqmid/releases/tag/v2026.12.11-immortalwrt-25.12.2.

## Fixes of the first hardware test (2026-12-12, `hwtest-fixes`)

The owner's test on the router (ImmortalWrt 25.12.2, DW5821E) found:

- **Old address after a mode change**: after `uqmi --set-network-modes
  lte` the modem set up its session again with a new address
  (10.103.148.106 to 10.93.13.229); uqmid's `status` and netifd kept the
  old one and no data went through. uqmid read the current settings only
  once per session. Now, while `live`, it reads them again 3 seconds after
  a NAS serving system indication or a WDS packet service "connected"
  indication, and every 30 seconds; other settings count as a new session
  (`session` in `status`, `session` event, a NOTICE log line). The
  protocol handler starts `uqmid-watch.sh` with `proto_run_command`; it
  ends when uqmid's session number differs from the one handed to netifd,
  netifd restarts the interface, the teardown keeps the session and the
  setup hands on the new addresses. This also covers reconnects that uqmid
  does by itself, which never reached netifd before.
- **`ifup wwan` on a live interface, `wwan_4` without address**: `down`
  answered at once while the stop was still pending, `status` said `live`
  with the old session, and the setup that netifd runs right after the
  teardown took it; `status` had no addresses by the time it read them, so
  no `wwan_4` was added. Now `down` goes to the new state `stop_iface`
  until the modem answered the stop (at most 10 seconds), `connected` is
  true only once the addresses of every family are read, and the handler
  waits for `live` and `connected`.
- **Every QMI message in the log**: "Transmit message", "Process message"
  and the FSM "Received Event" lines are debug level and left out unless
  uqmid runs with `-d` (`uci set uqmid.main.debug=1` for the init script).
  State changes are logged at info level, errors as before. Info and debug
  go to stdout, notice and up to stderr, so procd logs them as
  `daemon.info` and `daemon.err`.
- **`nas_get_network_time`** (NAS "Get Network Time" 0x007D, imported from
  libqmi) and uqmi `--get-network-time`, for OneManager's clock.
- **`notify_proto ... (Permission denied)` on teardown**: netifd refuses
  every protocol update while an interface is in teardown
  (`proto_ext_update_link` returns `UBUS_STATUS_PERMISSION_DENIED` in
  `S_TEARDOWN`), and upstream `qmi.sh` sends the same empty update. Left
  as `qmi.sh` has it; documented in docs/proto.md. The `wwan_4` line comes
  from netifd's DHCP protocol, not from this handler.
- **`plmn_description` of `nas_get_serving_system`** prints the modem's
  bytes as upstream uqmi does; left for parity (the golden tests compare
  with upstream). `nas_get_operator_name` gives the decoded names.

Tests (fake device): `test_session.SessionChange` (address change after
each indication and without one, same settings, a refused and an
unanswered check), `test_session.DownThenUp`, `test_session.Logging` and
`DebugLogging`, `test_proto.NewSession` (ifup on a live interface, static
and DHCP; the watch; the teardown that keeps the session; a stale flag),
and the network time tests in `test_methods_nas.py`. Every new uqmid and
handler test fails with the code of master `7a15239` (16 of 16 bug tests,
and the default logging test).

### Results of `hwtest-fixes`

| check | result |
|---|---|
| tests | 791 run, 791 pass with `UQMID_REQUIRE_ALL=1` (762 s) |
| stripped uqmid, native | 265480 bytes (master 261384; budget 307200) |
| stripped uqmi, native | 35024 bytes (as master) |
| uqmid memory, idle | 264 KB without libc (master in the same container 256 KB; budget 300 KB) |
| uqmid memory, live | 268 KB, also with indications subscribed |
| ImmortalWrt 25.12.2 `rockchip/armv8` | `uqmid-2026.12.12-r1.apk` 103493 bytes, `uqmi-2026.12.12-r1.apk` 9362 bytes |
| `check-package-size.sh`, uqmid | `/usr/sbin/uqmid` 238045 bytes, 235493 loaded (budget 307200): pass |
| `check-package-size.sh`, uqmi | `/sbin/uqmi` 28635 bytes, 24915 loaded |
| `check-install.sh --static`, the apks | 10 pass, 0 fail (it now also checks `/lib/netifd/uqmid-watch.sh`) |

The 8 KB more memory is not the line buffer of stdout (the same with it
off); the larger binary moves the data over one more page.

## IPv6 session check (2026-12-12, `ipv6-prefix-session`)

On the owner's router (DW5821E, ImmortalWrt 25.12.2, release 2026.12.12)
a dual-stack session restarted `wwan` every 10 to 30 seconds: the modem
answers every WDS "get current settings" with the same IPv6 /64 and a new
interface identifier and gateway, and the 30-second check counted each
answer as a new session (`session` 1 to 17 in 6 minutes). Now an IPv6
session has changed only when its prefix (the address masked to the prefix
length) or prefix length changed; while the prefix stays, the bearer keeps
the address, gateway and DNS of the session's start, so `status` and the
address on `wwan0` stay the same. IPv4 is compared as before.

The fake device now runs a sequence of replies per IP family: before, the
IPv6 "get current settings" fixture was used up by the first check and
every later IPv6 check got the IPv4 reply, which hid this case.

Tests: `test_session.IPv6SessionChange` (new interface identifiers and
gateways keep the session; a new prefix after them is one new session).
Both fail on the 2026.12.12 code. 793 tests run, 793 pass
(`UQMID_REQUIRE_ALL=1`). Router case: "Fixes of the 2026-12-12 dual-stack
test" in `docs/hardware-test.md`. Version 2026.12.13.

## What phases 3 to 6 needed

- Phase 3: `uqmi` built as a ubus client of uqmid (no `uqmi/dev.c`), the
  data-session commands refused with the documented error; `proto uqmid`
  with all `proto qmi` UCI options (the configure options listed above), a
  `qmi.sh` that hands the interface to uqmid; tests that old `proto qmi`
  configs come up through uqmid and that `uqmi` without uqmid fails without
  opening the device.
- Phase 4: SAR (0x11), LOC (0x10) from libqmi data files with attribution,
  TMD (0x18) by hand; the missing NAS and DMS messages of section 5; the
  `request` method with its CTL restrictions.
- Phase 5: `serving_system`, `signal`, `sms_new`, `nmea` events,
  `subscribe_indications`; the idle budget with default subscriptions.
- Phase 6: `uqmid` and client `uqmi` packages that replace upstream uqmi,
  migration note, install check on an OpenWrt rootfs or an opkg/apk dry run.

## The new session in place: `session-in-place`

On the router with release 2026.12.14 the internet came back 12 seconds
after the radio was on again, though uqmid had the new session after 2:
the watch looked every 5 seconds and then restarted the interface (netifd
down and up, a new DHCP client). Now the watch:

- wakes on uqmid's `session` and `state` events (`ubus listen` into a
  fifo), still reading `status` every 5 seconds without one;
- hands a new session's addresses on while the interface stays up: one
  netifd update without `keep` for the families the handler sets itself
  (`uqmid_static_update` in the handler), and for IPv4 with DHCP a new
  lease (udhcpc `USR2` then `USR1`; the DW5821E does not answer a renew of
  the old lease), checked against `status` within 6 seconds;
- restarts the interface as before when that fails, for DHCPv6, and when
  the handler passed no options.

The setup passes `ifname`, `dhcp`, `dhcpv6`, `defaultroute`, `peerdns` and
`zone` to the watch. Router test 2026-12-12 19:31: radio off and on and two
mode changes, each "addresses updated", `wwan` kept its uptime, IPv4 and
IPv6 worked after each (`docs/hardware-test.md`).

Tests in `test_proto.NewSession` (update in place, a second change after
it, waking on the event with a 60 s poll, udhcpc's signals, the netifd
renew without udhcpc, the restart when DHCP keeps the old address and for
DHCPv6). They need Linux and were written without a run; the cloud run is
the first.

## Router findings with OneManager (2026-12-12, `hwtest-round6`)

From switching the DW5821E between QMI and MBIM and rebooting the M28C
with OneManager on top of uqmid 2026.12.15:

- A `gone` modem reopened `/dev/cdc-wdm0` as soon as it was back, also
  after the modem moved to its MBIM USB configuration: uqmid's QMI
  requests starved umbim ("mbim message timeout") and MBIM never came up.
  uqmid now reopens only a node bound to `qmi_wwan` (sysfs
  `class/usbmisc/<node>/device/driver`; `UQMID_SYSFS` points the tests at a
  fake tree; a node without that entry counts as QMI, as before).
- `plmn_description` with undecoded UCS-2 bytes made invalid JSON: left out
  when it is not UTF-8 (docs/ubus-api.md).
- At router boot `uqmid.sh` gave up after 40 s ("No session after 40
  seconds") while the modem still booted, and restarted the interface once;
  the session came 4 s later. Seconds in `resync`/`unresponsive` (up to
  `UQMID_BOOT_GRACE`, 90) no longer count against the limit.
- Kept as uqmi prints them, on purpose (golden tests): the unnamed cell
  tables of `nas_get_cell_location_info` and the unnamed number of
  `dms_get_msisdn`.
- A hung QMI side: after a failed MBIM switch the DW5821E's QMI stayed dead
  through USB configuration resets and a uqmid restart; only a power cycle
  of the modem brought it back. uqmid cannot do that: it loops between
  `resync` and `unresponsive`. Recovering the modem (USB reset, then power
  cycle) is the caller's job, as OneManager does.
