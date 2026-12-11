# uqmid continuation: status

What is done, what was decided and what is left, phase by phase (see
`docs/plan.md`). Everything here was tested against the fake QMI device
(`tests/fakeqmi.py`), never on a modem; the cases for the owner's router
are in `docs/hardware-test.md`.

## How "green CI" is run

GitHub Actions is not used (the owner's account has no Actions). All builds
and tests run locally, and their results are reported here and in the
task thread. The workflow file `.github/workflows/ci.yml` from phase 0 is
still in the tree; whether to keep it is the owner's call.

Native build and tests (x86_64, Debian, Python 3.13):

```
scripts/build-deps.sh                 # libubox, ubus, talloc into .deps/install
cmake -S . -B build -DBUILD_UQMID=ON -DCMAKE_PREFIX_PATH=$PWD/.deps/install
cmake --build build
tests/build-reference.sh              # upstream uqmi 7914da4, test tree only
cd tests && UQMID_REQUIRE_ALL=1 python3 -m unittest discover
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
| 8 TODO/FIXME | all in `uqmid/*.c` and `*.h` closed (list below); `uqmid.proto.sh` ones go with phase 3 |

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
| logging.h | stderr, passed to syslog by procd |
| uqmid.proto.sh (4 TODOs) | phase 3, when the protocol handler is rewritten |

## Phase 2: next, split for parallel work

uqmi parity over ubus: one `<service>_<command>` method per uqmi command
with the same JSON as `uqmi -s`, plus the `uqmi` batch method, with golden
tests against upstream uqmi on the fake device. The work is split by
service so several sessions can work at once:

- `phase2-base`: the shared command engine, the golden test harness, the
  fixture layout and the method pattern, with CTL and WDA done as the worked
  example. Kept by the main thread, which also merges the service branches.
- `phase2-dms`, `phase2-nas`, `phase2-uim`, `phase2-wds`, `phase2-wms`: one
  branch each, from `phase2-base`.

The rules for those branches (how methods are added, one section of
`docs/ubus-api.md` per service, test command) are in
`docs/phase2-parallel.md` on `phase2-base`.

## What phases 3 to 6 need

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
