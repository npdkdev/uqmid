# uqmid continuation plan

Status: proposal, 2026-12-11. Work happens in a separate repository (a fork of
OpenWrt uqmi), not in OneManager. This file is self-contained so a session
without access to the OneManager repo or the test router can work from it.

## 1. Why

On the test router two QMI stacks open the same `/dev/cdc-wdm0`:

- netifd's `proto qmi` (`/lib/netifd/proto/qmi.sh`) runs `uqmi`, which opens
  the device directly for every call;
- OneManager runs `qmicli -p` through `qmi-proxy` (libqmi) for everything else.

`/dev/cdc-wdm*` is one message channel. With two readers, one can consume the
reply meant for the other. Seen on the router:

- `qmi-proxy` stops answering after each mode/band change and reconnect
  (`CID allocation failed in the CTL client: Transaction timed out`) until it
  is killed;
- a `uqmi --get-pin-status` process left behind for 108 minutes, orphaned,
  still holding the old, deleted `/dev/cdc-wdm0` after the USB device came
  back.

Goal: **uqmid replaces uqmi**. One process, uqmid, owns the QMI device and
manages the data connection. There is no longer any program that opens the
device for a single call, and no start/stop-network path outside uqmid. The
uqmi commands stay available, but every one of them is carried out by uqmid.
Everything else (netifd, LuCI, OneManager, scripts, users) talks to uqmid.
Measured on the router:

| Process | RSS | Private (anon) |
|---|---|---|
| uqmi (one call) | 972 KB | 88 KB |
| qmi-proxy (always running) | 6.0 MB | 476 KB |
| qmicli (each call, early reading) | ≥ 2.3 MB | 108 KB |
| minimal Go daemon (for comparison) | 4.8–6.7 MB | 2.3–4.4 MB |

uqmid (C, libubox, ubus) is the smallest way to reach that goal. Upstream
stopped working on it (last uqmid commit 2024-10-31), so we continue it.

## 2. Upstream baseline

- Repository: `https://git.openwrt.org/project/uqmi.git`, commit `7914da4`
  (2025-07-28, "uqmi: extend wda-get-data-format").
- Layout:
  - `common/`: QMI message helpers, enums, MBIM bits.
  - `data/`: libqmi-style JSON service definitions and Perl generators
    (`gen-code.pl`, `gen-header.pl`). Built services: ctl dms nas pds wds wms
    wda uim. Present but not built: oma, pbm.
  - `uqmi/`: the CLI.
  - `uqmid/`: the daemon, built with `-DBUILD_UQMID=ON`. Extra deps: talloc,
    libubus. `uqmid/osmocom/`: libosmocore FSM v1.9.0 (GPLv2+) ported to
    uloop.
- Licence: source files are LGPL-2+, the osmocom FSM is GPLv2+, the OpenWrt
  package is GPL-2.0. Keep the fork GPL-2.0-or-later compatible; do not copy
  code from libqmi C sources. libqmi JSON data files (LGPL-2.1+) may be imported
  as data, with attribution.

### uqmi CLI (98 commands)

- ctl/general: version, sync, set/get_client_id, ctl_set_data_format
- dms: get_capabilities, get_pin_status, verify_pin1/2, set_pin1/2_protection,
  set_pin, change_pin1/2, unblock_pin1/2, set_puk, set_new_pin, get_iccid,
  get_imsi, get_imei, get_msisdn, get/set_operating_mode, reset,
  set_fcc_authentication
- nas: set_system_selection, set_network_modes, initiate_network_register,
  set/get_plmn, set_mcc, set_mnc, network_scan, get_signal_info,
  get_serving_system, set_network_preference, set_roaming, get_system_info,
  get_lte_cphy_ca_info, get_cell_location_info, get_tx_rx_info
- uim: slot, verify_pin1/2, get_sim_state, power_off, power_on, channel_id,
  open/close_logical_channel, send_apdu
- wda: set/get_data_format, uplink/downlink aggregation protocol, max
  datagrams, max size, flow_control
- wds: start/stop_network, apn, auth, username, password, ip_family(_pref),
  autoconnect(_settings), profile, get_packet_service_status, reset,
  get_profile_settings, set/get_default_profile, get_profile_list,
  create/modify/delete_profile, pdp_type, no_roaming, get_current_settings,
  bind_mux, ep_type, ep_iface, set_lte_attach_pdn
- wms: storage, list_messages, delete_message, get_message, get_raw_message,
  send_message(_smsc/_target/_flash)

netifd's `qmi.sh` uses these options: `--apn --auth-type --autoconnect
--get-client-id --get-current-settings --get-data-status --get-pin-status
--get-plmn --get-serving-system --mcc --mnc --modify-profile
--network-register --network-scan --password --pdp-type --profile
--release-client-id --set-client-id --set-data-format
--set-device-operating-mode --set-ip-family --set-network-modes --set-plmn
--start-network --stop-network --sync --uim-get-sim-state --uim-power-off
--uim-power-on --uim-slot --uim-verify-pin1 --username --verify-pin1
--wda-get-data-format --wda-set-data-format`.

### uqmid today

- About 4,400 lines of C. Modem FSM states: IDLE, WAIT_UIM, RESYNC,
  GET_VERSION, GET_MODEL, POWEROFF, CONFIGURE_MODEM, CONFIGURE_KERNEL, POWERON,
  NETSEARCH, REGISTERED, START_IFACE, LIVE, FAILED, DESTROY. SIM FSM: IDLE,
  WAIT_UIM_PRESENT, GET_INFO, CHV_PIN, CHV_PUK, READY, FAIL_*,
  NO_PIN_TRIES_LEFT, FAILED, DESTROY.
- About 26 QMI messages used (ctl cid/sync/version; dms ids, manufacturer,
  model, revision, operating mode, imsi; nas serving system, network search,
  register indications; uim card status, slot status, read transparent, verify
  and unblock pin; wda set data format; wds current settings, packet status,
  profile list, modify profile, start and stop network).
- ubus: `uqmid` with `add_modem{name,device,driver}`, `remove_modem{name}`,
  `enable_gsmtap{target}`; per modem `uqmid.modem.<name>` with
  `configure{apn,pin,puk,roaming,username,password}`, `remove`, `opmode`,
  `networkstatus`, `dump`.
- netifd: `uqmid/uqmid.proto.sh`, hotplug and init scripts.
- 54 TODO/FIXME comments. Known gaps: IPv4 only (no dual stack), MBIM not
  implemented, partial reads not handled, indications framework present but
  only NAS network-reject is registered, no re-sync when a service vanishes,
  missing information treated as success in several places.

## 3. Target

1. **uqmid replaces uqmi.** It is the only code that opens `/dev/cdc-wdm*` and
   multiplexes all clients internally (CID per service, transaction ids,
   timeouts).
2. **The data connection belongs to uqmid alone.** Bring-up, start/stop
   network, reconnect and teardown are done by uqmid's FSM, driven by netifd
   `proto uqmid` (ifup/ifdown) or by its ubus methods. Nothing else issues WDS
   start/stop network.
3. **All uqmi commands through uqmid**: every uqmi command is available as a
   ubus method with the same parameters and the same JSON result fields as
   `uqmi -s` printed.
4. **`uqmi` becomes a client of uqmid.** The command keeps its options and its
   JSON output, but it only talks to uqmid over ubus; the code that opens the
   device (`uqmi/dev.c` path) is removed from the client. If uqmid is not
   running, `uqmi` fails with a clear error instead of touching the device.
   Data-session commands (`--start-network`, `--stop-network`,
   `--set-autoconnect`, `--release-client-id`/`--set-client-id`/
   `--get-client-id`) are not passed to the modem: they return an error that
   names the replacement (`ifup`/`ifdown`, or `ubus call uqmid.modem.<name>
   up/down`). The same applies to `--sync`, which would reset every client.
5. **Extra features OneManager needs** (section 5).
6. **Generic raw request** method for anything not wrapped yet.
7. **Events**: modem indications forwarded as ubus events.
8. **Robust lifecycle** for the failure modes seen in the field (section 6).
9. Small: stripped uqmid binary ≤ 300 KB, idle private memory (anon RSS)
   ≤ 300 KB, no busy polling. The `uqmi` client stays a small separate binary
   (or `uqmid` invoked as `uqmi` through a symlink, whichever is smaller).

## 4. ubus API contract

Object names:

- `uqmid`: `add_modem`, `remove_modem`, `list` (new: names, devices, states),
  `enable_gsmtap`.
- `uqmid.modem.<name>`:
  - existing: `configure`, `remove`, `opmode`, `networkstatus`, `dump`;
  - connection: `up`, `down` (what ifup/ifdown call), `status`;
  - per service, one method per uqmi command, named `<service>_<command>`
    (e.g. `nas_get_signal_info`, `wds_get_profile_list`,
    `wms_list_messages`). Arguments mirror the uqmi option values. The result
    is the same JSON object `uqmi -s` prints for that command;
  - `request{service:int, message:int, tlvs:[{type:int, value:hex}],
    timeout_ms:int}` → `{result:int, error:int, tlvs:[{type, value:hex}]}`.
    Allocates or reuses a CID for that service. Must not allow CTL messages
    that change daemon state (allocate/release CID, sync, set data format):
    those return an error;
  - `subscribe_indications{service, message}` /
    `unsubscribe_indications{...}` (or a fixed default set, see section 7).
- Errors: ubus status plus `{"error": "<uqmi error string>"}` with the same
  strings uqmi prints (`"Not supported"`, `"UIM uninitialized"`, ...) because
  netifd scripts grep for them.

Write the contract down in `docs/ubus-api.md` in the fork before coding, with
one example request and reply per method.

## 5. Features OneManager needs beyond uqmi

OneManager currently calls these through `qmicli -p`:

| Need | qmicli command | uqmi today | Work |
|---|---|---|---|
| Device ids, model, revision, manufacturer, operating mode | dms-get-ids/-model/-revision/-manufacturer/-operating-mode | partly (imei, opmode) | add ubus methods |
| MSISDN | dms-get-msisdn | yes | ubus method |
| Signal | nas-get-signal-info | yes | ubus method |
| Serving system, home network | nas-get-serving-system, nas-get-home-network | serving yes, home no | add home network |
| Operator name | nas-get-operator-name | no | add message + method |
| Cell location (serving + neighbours) | nas-get-cell-location-info | yes | ubus method |
| RF band info (band, EARFCN, bandwidth) | nas-get-rf-band-info | no | add message + method |
| Band and mode preference get/set | nas-get/set-system-selection-preference | set partly (modes), get no | full get/set incl. LTE band mask (extended TLV) |
| SIM card status, read EF | uim-get-card-status, uim-read-transparent | sim state yes, read no | add read transparent method |
| SIM slot power cycle (hot swap) | uim-sim-power-off/on | yes | ubus method |
| Packet service status | wds-get-packet-service-status | yes | ubus method |
| SAR RF state get/set | sar-rf-get-state, sar-rf-set-state | no service | new SAR service (0x11) |
| GNSS start/stop and NMEA | loc-start, loc-stop, loc-follow-nmea | no service | new LOC service (0x10); NMEA as ubus events |
| Thermal levels | (raw QMUX in OneManager) | no service | new TMD service (0x18): get device list 0x0020, get level 0x0022 (TLV 0x01 device id; reply TLV 0x10 level, 0x11 mitigation) |

Take message ids and TLV layouts from libqmi's JSON data files (import the SAR
and LOC definitions; verify every id against the libqmi file you import).
TMD is not in libqmi as far as we know: define it by hand from the ids above.

SMS: OneManager reads SMS over AT today. Full WMS parity (section 3) is still
in scope because uqmi has it.

## 6. Lifecycle and robustness requirements

From the test router (Dell DW5821E, Foxconn T77W968 firmware
F1.0.0.5.2.GC.013, QMI mode, USB id 413c:81d7, raw-ip `wwan0`, ImmortalWrt on
an RK3528 aarch64 board, uqmi 2025.07.30):

1. **Device disappears** (hard power cycle, USB reset, firmware reboot): the
   fd returns errors or the node is deleted. uqmid must close the fd, drop all
   CIDs, mark the modem `gone`, emit an event and wait for the hotplug add of
   the same device, then re-sync (CTL sync, new CIDs). Never keep a deleted
   node open.
2. **Modem stops answering** while the node exists: every request has a
   timeout (default 5 s, 30 s for network scan, configurable). After N
   consecutive timeouts on one service, re-sync CTL; after that fails, report
   `unresponsive` over ubus and as an event. Recovering from that (USB
   configuration reselect) stays outside uqmid.
3. **No orphans**: uqmid has no child processes. The `uqmi` client exits on
   ubus timeout and never opens the device.
4. **SIM hot swap**: after a SIM change the modem may ignore the new card until
   the slot is powered off and on. Provide `uim_power_off`/`uim_power_on`, and
   in the SIM FSM, when a card is reported absent or in error after being
   present, try one slot power cycle before going to `FAIL_NO_SIM_PRESENT`.
5. **Dual stack**: IPv4, IPv6 and IPv4v6 (two WDS clients with the IP family
   set) as in netifd `qmi.sh`.
6. **Data format**: raw-ip and QMAP via WDA, matching what `qmi.sh` does.
7. **Reconnect** with backoff when packet service drops, without restarting
   the daemon.
8. Fix or close every TODO/FIXME in `uqmid/`; list what was decided for each in
   the PR description.

## 7. Events

Broadcast on ubus with type `uqmid.modem.<name>.<event>`:

- `state` (modem FSM state changes, gone/unresponsive),
- `sim` (SIM FSM changes),
- `serving_system` (NAS serving system indication),
- `signal` (NAS signal info indication with configurable thresholds),
- `packet_service` (WDS packet service status),
- `sms_new` (WMS event report),
- `nmea` (LOC NMEA).

Default subscriptions: state, sim, serving_system, packet_service. The rest
only when a client asked (`subscribe_indications`) so idle cost stays low.

## 8. Packaging

- One source, packages: `uqmid` (daemon, netifd `proto uqmid`, hotplug, init)
  and `uqmi` (client only). The new `uqmi` package depends on `uqmid` and
  replaces the upstream `uqmi` package (same name, higher version, or
  `PROVIDES`/`CONFLICTS`), so a router never has a device-opening uqmi.
  Dependencies: libubus, libubox, libblobmsg-json, libjson-c, libtalloc.
- `proto uqmid` in netifd with the same UCI options as `proto qmi` (apn, auth,
  username, password, pincode, pdptype, profile, delay, modes, autoconnect,
  plmn).
- Existing configs with `option proto 'qmi'`: ship a `qmi.sh` that hands the
  interface to uqmid (same behaviour as `proto uqmid`), so old configs and
  LuCI's QMI page keep working without the one-shot start/stop path.
- Migration note: what changes for users, how to go back to upstream uqmi
  (reinstall the upstream package).
- Targets to build in CI: x86_64 (native tests), aarch64_generic
  (ImmortalWrt/OpenWrt SDK) and one mipsel target.

## 9. Testing without hardware

The cloud session has no modem. Build these:

1. **Fake QMI device**: a small program (C or Python in `tests/`) that serves a
   pty or a unix socketpair standing in for `/dev/cdc-wdm0`, answers CTL
   (sync, allocate/release CID) and scripted service replies from fixture
   files, can drop replies, delay them, send indications, and "vanish". uqmid
   gets a test-only option to open that path.
2. **Golden tests for uqmi parity**: for each command, a fixture QMI reply and
   the expected JSON. Upstream uqmi (commit `7914da4`, built in the test tree
   only, never shipped) produces the reference output against the fake
   device; the new `uqmi` client through uqmid must print exactly the same.
   Data-session commands are tested for the documented error instead.
3. **Lifecycle tests**: device vanish/return, timeouts and re-sync, SIM
   absent → power cycle → ready, packet service drop → reconnect, two clients
   in parallel (netifd bring-up and a monitoring client), and a check that
   the shipped `uqmi` client never opens the device (no `open()` of the
   device path).
4. **Resource test**: stripped binary size and anon RSS after 10 minutes idle
   with default subscriptions; fail CI above the budget in section 3.
5. Run ubusd locally in CI for the ubus tests.

Hardware tests are done by the owner later on the router; write the checklist
in `docs/hardware-test.md` (bring-up, reconnect, mode change, band change, SIM
swap, USB power cycle, 24 h soak with memory readings).

## 10. Phases

| Phase | Content | Done when |
|---|---|---|
| 0 | Fork, build (native + OpenWrt SDK), CI, fake device, `docs/ubus-api.md` | CI builds all targets; one CTL sync test passes against the fake device |
| 1 | Lifecycle hardening (section 6) and FIXMEs | lifecycle tests pass |
| 2 | uqmi parity over ubus (all 98 commands) | golden tests pass through ubus |
| 3 | `uqmi` becomes a uqmid client; device access removed from it; `proto uqmid` and the `qmi.sh` hand-over | old `proto qmi` configs come up through uqmid; `uqmi` without uqmid fails cleanly (fake device tests) |
| 4 | Extra services and methods (section 5) and `request` | each has a golden test |
| 5 | Events (section 7) | event tests pass, idle budget met |
| 6 | Packaging that replaces upstream uqmi, migration doc, hardware checklist | packages install on an OpenWrt rootfs in CI (or `opkg/apk` dry run) |

Keep commits small and upstreamable (one feature per commit, upstream commit
style `uqmid: <area>: <change>`, Signed-off-by lines), so they can be offered
to OpenWrt later.

## 11. Rules

- No personal data in the repo: no IMSI, ICCID, IMEI, MSISDN, phone numbers,
  locations or cell ids from real devices in fixtures. Use made-up values.
- Do not change the JSON output of uqmi commands; only add. The only
  behaviour change allowed is the documented refusal of data-session
  commands.
- No writes to flash from uqmid (state stays in RAM).
- Every blocking call has a timeout.
- C style of upstream (tabs, gnu99, `-Wall -Werror` must stay clean).

## 12. Later, in OneManager (not part of the fork work)

- A Go ubus client (talk to the ubusd socket directly, or run `ubus call` at
  first) and a `modem/qmi` runner that uses uqmid methods instead of qmicli.
- Drop `qmi-proxy`, `qmicli` and libqmi from the router once every call is
  covered.
- Switch `wwan` to `proto uqmid`; going back means reinstalling upstream
  uqmi.
