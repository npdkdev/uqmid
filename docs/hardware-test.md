# Hardware test checklist

Everything uqmid does was tested against the fake QMI device only. These
are the cases for the owner to run on the router (Dell DW5821E, ImmortalWrt
on RK3528, see `docs/plan.md` section 6). For each, note the result, the
`ubus call uqmid.modem.<name> status` output and the log (`logread -e
uqmid`).

Setup: install the uqmid package, `ubus call uqmid add_modem '{"name":
"wwan", "device": "/dev/cdc-wdm0"}'`, and watch events with `ubus listen
'uqmid.*'` in a second shell.

## Phase 1

1. **Bring-up**: `configure` with the APN, then `up`. Expect `live`, an
   IPv4 address, gateway and DNS in `status`, and traffic through `wwan0`.
2. **Down and up**: `down` (expect `registered`, no session), `up` again.
3. **Dual stack**: `configure` with `pdptype` `ipv4v6`, `up`. Expect both
   `ipv4` and `ipv6` in `status`. With an APN that gives IPv4 only, expect
   `live` with `last_error` naming IPv6.
4. **Reconnect**: drop the session from the network side (or move the
   router out of coverage). Expect the `packet_service` event, then
   reconnects after 1, 2, 4 … s until `live` again.
5. **No autoconnect**: `configure` with `autoconnect` false, drop the
   session. Expect `registered` with `last_error` `Connection lost`.
6. **SIM PIN**: a SIM with a PIN. Expect `pin_required` in the `sim` event,
   then `ready` after `configure` with `pin`. With a wrong PIN, expect one
   try only (`uqmi --uim-get-sim-state` or the `sim` event shows 2 tries).
7. **SIM PUK**: a blocked SIM, `configure` with `puk` and a new `pin`.
8. **SIM hot swap**: remove the SIM while `live`, insert another one.
   Expect the `sim` events, at most one slot power cycle per check, and a
   new session after `up`. Note whether the modem saw the new card without
   the power cycle, and whether the session needed a modem restart.
9. **No SIM**: start without a SIM. Expect one power cycle, `sim` event
   `absent`, and `last_error` `No SIM` after `up`.
10. **USB power cycle**: cut the modem's power or reset the USB port. Expect
    `gone`, then `resync` and the previous state when the device is back;
    no leftover fd (`ls -l /proc/$(pidof uqmid)/fd`).
11. **Unresponsive modem**: if it can be provoked (firmware hang), expect
    `unresponsive` after the timeouts and recovery when it answers.
12. **Memory**: after 24 h with the session up, the anonymous memory of
    uqmid (`grep -E 'Anonymous' /proc/$(pidof uqmid)/smaps | awk '{s+=$2}
    END {print s}'`) stays under 300 KB and does not grow.

Later phases add mode change, band change and the uqmi parity commands.

## Phase 2: uqmi commands over ubus

Run each with the modem added and idle (`up` not needed), and compare with
what upstream uqmi printed for the same command before uqmid was installed
(or on another router).

1. **Versions**: `ubus call uqmid.modem.<name> ctl_version` lists the same
   services and versions as `uqmi -s -d /dev/cdc-wdm0 --get-versions` did.
2. **WDA data format**: `ubus call uqmid.modem.<name> wda_get_data_format`.
   Note the reply. Then, with the interface down,
   `wda_set_data_format '{"value": "raw-ip"}'` and get again: the
   `link-layer-protocol` is `raw-ip`. Modems without WDA answer
   `Not supported`; note which.
3. **WDA aggregation**: only on a modem that supports QMAP:
   `wda_set_data_format '{"value": "raw-ip", "ul_aggregation_protocol":
   "qmap", "dl_aggregation_protocol": "qmap", "dl_datagram_max_count":
   "32", "dl_datagram_max_size": "31744"}'` and get. Note what the modem
   accepted; it may lower the sizes. Set it back to what step 2 showed.
4. **One at a time**: run `ubus call uqmid.modem.<name> nas_get_signal_info`
   in a loop from two shells for a minute. No error other than `Too many
   requests` (only with many shells), no `Request timed out`.


## Phase 2: `dms`

Run with the modem added and idle, and compare with what upstream uqmi
printed for the same command (`uqmi -s -d /dev/cdc-wdm0 <option>`). The
fake device answers these from fixtures; only the modem shows the real
values. Do not post the ids anywhere.

1. **Ids**: `dms_get_imei`, `dms_get_imsi`, `dms_get_iccid`,
   `dms_get_msisdn` give the same strings as `--get-imei`, `--get-imsi`,
   `--get-iccid`, `--get-msisdn`. A SIM without a stored number answers
   `dms_get_msisdn` with an error or no data; note which.
2. **Capabilities**: `dms_get_capabilities` equals `--get-capabilities`.
   Note the `networks` list (an `"unknown"` entry means a radio number
   uqmi has no name for; upstream uqmi would have crashed there).
3. **PIN status**: `dms_get_pin_status` equals `--get-pin-status`. Some
   modems refuse the DMS PIN messages and only take the UIM ones; note
   the error (e.g. `"Not supported"`).
4. **PIN, only with a test SIM whose PIN and PUK you know**, PIN1 enabled:
   `dms_verify_pin1 '{"value": "<pin>"}'` gives no data and the status
   becomes `verified`. One wrong PIN gives `"Incorrect PIN"` and one
   verify try less; verify with the right PIN to get the tries back. Never
   use up the tries.
5. **PIN protection**: `dms_set_pin1_protection '{"pin": "<pin>", "value":
   "disabled"}'`, then the status shows `disabled`; set it back with
   `"enabled"`. Without `pin`: `"Missing argument"`, nothing sent.
6. **Change PIN**: `dms_change_pin1 '{"pin": "<pin>", "new_pin": "<other>"}'`
   then change it back the same way.
7. **Operating mode**: with the interface down,
   `dms_set_operating_mode '{"value": "low_power"}'` then
   `dms_get_operating_mode` gives `low_power`; set `online` again. Bring
   the interface up afterwards: uqmid sets the mode it needs itself.
8. **Too long**: `dms_verify_pin1` with a 300 character value answers
   `"Invalid argument"`, and uqmid keeps running.
9. **FCC**: only on a modem that needs FCC unlock (some Dell/Foxconn
   cards): `dms_set_fcc_authentication` gives no data or `"Not
   supported"`, as `--fcc-auth` did.

## Phase 2: `uim`

With the modem added and idle. Compare each answer with what upstream
`uqmi -s -d /dev/cdc-wdm0` printed for the same command.

1. **SIM state**: `ubus call uqmid.modem.<name> uim_get_sim_state` gives the
   same fields as `uqmi --uim-get-sim-state`. Note `card_application_state`
   and the tries.
2. **Verify PIN**: only with a SIM that has a PIN and more than one try
   left: `uim_verify_pin1 '{"value": "<pin>"}'` with the right PIN (no
   reply data). Do not try a wrong PIN on a SIM with one try left.
3. **Power cycle**: with the interface down, `uim_power_off '{"uim_slot":
   "1"}'`, then `uim_get_sim_state` (expect `{}` or the card in an error
   state), then `uim_power_on '{"uim_slot": "1"}'` and `uim_get_sim_state`
   again. Note the `sim` events uqmid sent meanwhile and whether uqmid
   powered the card on by itself after the power off.
4. **Missing slot**: `uim_power_off` without `uim_slot` answers
   `UIM-Slot not set. Use --uim-slot <slot> to set it.` and the SIM stays
   on.
5. **Logical channel**: only if the card has an application to select
   (e.g. the USIM AID from the card, or one the owner knows), in one call:
   `ubus call uqmid.modem.<name> uqmi '{"args": ["--uim-slot", "1",
   "--uim-channel-open", "<aid>", "--uim-channel-id", "<id>",
   "--uim-apdu-send", "<harmless READ>", "--uim-channel-close"]}'`, with
   `<id>` the `channel_id` a first open answered. Note `sw1`, `sw2` and the
   APDU response. Then open again with `uim_open_logical_channel` alone,
   and check that a second, separate `uim_send_apdu` on that channel is
   refused (the channel closed with its client, as after a uqmi call).
   Modems without these messages answer `Not supported`; note which.

## Phase 2: `wds`

Run with the modem added. Steps 1 to 3 only read; note every reply. Do the
profile changes (5 to 7) only on a spare profile index and with the
interface down, and put the profile back as step 2 showed it.

1. **Data status**: `ubus call uqmid.modem.<name> wds_get_packet_service_status`
   says `disconnected` with the interface down and `connected` after
   `ifup`.
2. **Profiles**: `wds_get_profile_list '{"value": "3gpp"}'`, then
   `wds_get_profile_settings '{"value": "3gpp,<index>"}'` for each index,
   and `wds_get_default_profile '{"value": "3gpp"}'`. The same as
   `uqmi -s --get-profile-list 3gpp` (and the others) printed before. Note
   any field that is missing; a profile without an APN now leaves `apn`
   out instead of crashing.
3. **Current settings**: with the interface up,
   `wds_get_current_settings`. The IPv4 address, gateway, DNS and MTU match
   `ubus call network.interface.<iface> status`. Note whether the modem
   sends `domain-names` (the reply is then not valid JSON, as in uqmi).
4. **Reset**: skip `wds_reset` on a live router; it drops the WDS state of
   every client. Try it only with the interface down, then `ifup`.
5. **Create and delete**: `wds_create_profile '{"value": "3gpp", "apn":
   "test.example", "pdp_type": "ipv4v6"}'` gives `created-profile`; get its
   settings; `wds_delete_profile '{"value": "3gpp,<created>"}'` and list
   again.
6. **Modify**: on the created profile (before deleting it),
   `wds_modify_profile '{"value": "3gpp,<n>", "auth_type": "chap",
   "username": "u", "password": "p", "no_roaming": "true"}'` and get its
   settings: the fields changed.
7. **IP family**: with the interface down, `wds_set_ip_family '{"value":
   "ipv6"}'`, then `wds_get_current_settings`; then `ifup` and check that
   the session still comes up with the configured PDP type. The get
   answers for IPv4: the family was set on a client of that call only.
8. **Bind mux**: only on a modem with QMAP and uqmid set up for it: note
   whether `wds_bind_mux '{"value": "1", "endpoint_type": "hsusb",
   "endpoint_iface": "4"}'` is accepted (interface number from
   `/sys/class/net/<wwan>/device/bInterfaceNumber`).
9. **Refused**: `ubus call uqmid.modem.<name> uqmi '{"args":
   ["--start-network", "--apn", "x"]}'` answers `ok` false with the
   refusal and the session is not touched.

## Phase 2: `wms`

Use a SIM that can receive SMS. Do not send to real numbers other than your
own; every step below sends at most one SMS, to the SIM in the modem.

1. **List**: send one SMS to the SIM from another phone, then
   `ubus call uqmid.modem.<name> wms_list_messages` and with
   `'{"storage": "me"}'`. Note which storage has it; compare with
   `uqmi -s -d /dev/cdc-wdm0 --list-messages` on a router without uqmid.
2. **Read**: `wms_get_message '{"value": "<id>"}'` for that id. Expect
   `sender`, `timestamp` and `text` as sent. List again and note whether the
   modem marked it read (it drops out of the list).
3. **Raw**: `wms_get_raw_message '{"value": "<id>"}'`: the PDU in hex.
4. **Alphabets**: receive a text with accents or emoji (arrives as UCS-2,
   `ucs-2` hex) and a long text (concatenated: `concat_*` fields on each
   part). Note the fields.
5. **Delete**: `wms_delete_message '{"value": "<id>"}'`, then read the same
   id: the modem answers an error (note which).
6. **Send to yourself**: `wms_send_message '{"value": "test",
   "send_message_target": "<the SIM's own number>"}'`. Expect no error and
   the SMS back on the SIM (step 1). Note any error and the operator.

## Phase 2: `nas`

Run each with the modem added and the SIM registered, and compare with
`uqmi -s -d /dev/cdc-wdm0 <option>` on the same modem (stop uqmid first, or
use another router with the same modem). Note any reply that differs, and
any field that prints `unknown`.

1. **Serving system and system info**: `nas_get_serving_system` and
   `nas_get_system_info`; compare with `--get-serving-system` and
   `--get-system-info`.
2. **Signal**: `nas_get_signal_info` on LTE, and on 5G NR where the modem
   and the network have it (`nr5g` and `nr5g_*` fields).
3. **Cells**: `nas_get_cell_location_info` and `nas_get_lte_cphy_ca_info`;
   on a site with carrier aggregation the `secondary_N` entries show.
   `nas_get_tx_rx_info '{"value": "lte"}'` (and `5gnr` where supported).
4. **Selection**: `nas_get_plmn`, then `nas_set_system_selection
   '{"set_network_modes": "lte"}'`, `nas_get_serving_system` (still on LTE),
   and back with `'{"set_network_modes": "all"}'`. Then
   `'{"set_network_roaming": "off"}'` and back to `any`.
5. **Manual PLMN**: only if the owner wants to test it: `nas_set_plmn` with
   the home network's mcc and mnc, `nas_get_plmn` shows `manual`; then
   `nas_set_plmn '{"mcc": "0", "mnc": "0"}'` and `nas_get_plmn` shows
   `automatic`. Make sure the modem registers again afterwards.
6. **Register**: `nas_initiate_network_register`; the modem stays (or gets)
   registered.
7. **Scan**: `ubus -t 60 call uqmid.modem.<name> nas_network_scan`. Note how
   long it takes; it must finish under 30 seconds or answer
   `Request timed out`. `nas_get_signal_info` answers right after it.

## Phase 4: `phase4-uim`

`uim_read_transparent` was tested against the fake device only. With the
modem added and the SIM ready (PIN entered):

1. **ICCID on the card session**: `ubus call uqmid.modem.<name>
   uim_read_transparent '{"value": "2fe2", "uim_file_path": "3f00",
   "uim_slot": "1"}'`; `data` is the ICCID with each pair of digits swapped
   (compare with the number printed on the SIM card), `sw1` 144, `sw2` 0. Note if the modem refuses the card session.
2. **IMSI on the USIM application**: `'{"value": "6f07", "uim_file_path":
   "3f007fff"}'` (no slot); `data` is the EF IMSI (length byte, then the
   digits swapped in pairs). Then the same with `"uim_slot": "1"`: note
   whether the modem reads it on the card session too or answers an error
   (and which).
3. **SPN**: `'{"value": "6f46", "uim_file_path": "3f007fff"}'`; the
   operator name in hex after the first byte, padded with `ff`. A SIM
   without SPN: note the error text (expected `SIM file not found`).
4. **Wrong path**: `'{"value": "6f07", "uim_file_path": "3f00"}'`: note the
   error, and that uqmid answers within the timeout.
5. **Large file**: a file over 2000 bytes, if the SIM has one (e.g.
   `'{"value": "6f3c", "uim_file_path": "3f007fff"}'`, SMS, record based so
   it may answer an error instead): `Answer too large` or the error, never a
   hang.
6. **Dual SIM modem**: with a card in slot 2, `uim_slot` `2` and the ICCID
   of step 1.

## Phase 4: `phase4-tmd`

TMD (0x18) was defined by hand from the ids in `docs/plan.md`; only the
fake device has answered it so far. With the modem added (any state):

1. **Device list**: `ubus call uqmid.modem.<name> tmd_get_devices`. Note
   the reply. Expected: `devices` names the modem's mitigation devices
   (on Qualcomm modems ids like `pa`, `modem`, `modem_skin`) and
   `max_level` a small number for each. An error, an empty list on a modem
   that OneManager reads levels from, or ids that look cut or garbled
   mean the list layout in `data/qmi-service-tmd.json` is wrong: note the
   reply and the `uqmid` log lines (`logread -e uqmid`).
2. **Level**: `ubus call uqmid.modem.<name> tmd_get_level '{"value":
   "<id>"}'` for each id of step 1. Expected: `level` and `mitigation`
   between 0 and that device's `max_level`, the same numbers OneManager
   shows for it. Note any id that answers an error.
3. **Unknown id**: `tmd_get_level '{"value": "no_such_device"}'`. Note
   the error text (the fake device answers "Invalid argument").
4. **No TMD**: on a modem without the service, both methods answer an
   error and uqmid stays up (`ubus call uqmid.modem.<name> status`).

## Phase 4: `phase4-request`

Run each with the modem added and the SIM registered (tested so far only
against the fake device). Note any reply that differs from what is written
here.

1. **DMS**: `ubus call uqmid.modem.<name> request '{"service": 2,
   "message": 37}'` (get IDs). `result` is 0 and the TLVs hold the IMEI as
   ASCII hex; compare with `uqmi -d /dev/cdc-wdm0 --get-imei` (stop uqmid
   first, or use another router with the same modem).
2. **NAS**: `request '{"service": 3, "message": 36}'` (get serving system);
   `result` 0, and TLV 1 starts with `01` when registered.
3. **QMI error**: `request '{"service": 2, "message": 32766}'` answers with
   `result` 1 and an `error` (usually 71 or 94), not a ubus error.
4. **CTL**: `request '{"service": 0, "message": 33}'` lists the services;
   `request '{"service": 0, "message": 34}'` is refused.
5. **During a run**: start `ubus -t 60 call uqmid.modem.<name>
   nas_network_scan` and, while it runs, the DMS request of step 1 from a
   second shell; the request answers only after the scan.
6. **Timeout**: `request '{"service": 3, "message": 33, "timeout_ms": 1}'`
   (network scan) answers `Request timed out`, and uqmid keeps answering
   step 1 afterwards.

## Phase 3: `phase3-configure`

Run with the modem added, the SIM unlocked and no session up; `down`
between steps. Note any step whose result differs, with the modem model.

1. **Profile and credentials**: `configure` with the operator's `apn`, and
   `auth`, `username` and `password` where the operator needs them, then
   `up`: the session comes up. `wds_get_profile_settings` on the modem's
   first 3GPP profile shows that APN.
2. **Configured profile**: `configure '{"profile": "<n>"}'` with a profile
   that already holds the right APN, then `up`: the session comes up and
   that profile is not changed (compare `wds_get_profile_settings` before
   and after).
3. **IPv4 and IPv6**: `pdptype` `ipv4v6` with a `v6apn` (or `v6profile`)
   where the operator has one: both families come up.
4. **Modes**: `configure '{"modes": "lte"}'`, `up`: `nas_get_system_selection`
   or `nas_get_serving_system` shows LTE only. Then `modes` `all` and `up`
   again.
5. **PLMN**: only if the owner wants to test it: `plmn` with the home
   network's MCCMNC, `up`: `nas_get_plmn` shows `manual` and the session
   comes up. Then `plmn` `"0"`, `up`: `nas_get_plmn` shows `automatic`.
   Make sure the modem registers again afterwards.
6. **Timeout**: without the antenna (or in a place with no signal),
   `configure '{"timeout": 15}'` and `up`: after 15 to 20 seconds the state
   is `failed` with `last_error` `Network registration failed`. With the
   antenna back, `up` again: the session comes up.

## Phase 5: `phase5-events`

Add the modem with the SIM in, and watch the events in a second shell with
`ubus listen 'uqmid.modem.*'`. Note any event that is missing or whose
fields differ from the matching `nas_get_*` call.

1. **Serving system**: from the start of network search a
   `uqmid.modem.<name>.serving_system` event arrives, and the state reaches
   `live` without waiting 5 seconds after the modem registers. Its fields
   match `nas_get_serving_system` called right after.
2. **Signal**: `subscribe_indications '{"event": "signal", "thresholds":
   [-100, -85, -70]}'`, then move the router (or shield the antenna) so the
   RSSI crosses a threshold: `signal` events arrive with the fields of
   `nas_get_signal_info`. `unsubscribe_indications '{"event": "signal",
   "thresholds": [-100, -85, -70]}'`; no more `signal` events.
3. **New SMS**: `subscribe_indications '{"event": "sms_new"}'`, send an SMS
   to the SIM: one `sms_new` event with `storage` and `index`;
   `wms_get_message '{"value": <index>}'` reads it. Unsubscribe, send another
   SMS: no event.
4. **Modem gone and back**: with both subscriptions on, unplug the modem (or
   power-cycle it), plug it back: once the state is `live` again, step 2 and step 3
   give events without subscribing again.

## Phase 4: `phase4-dms`

The DMS methods beyond uqmi, on a modem uqmid has brought up. Note any
field that is missing or differs from what `qmicli -d <dev> --device-open-proxy
--dms-get-ids` (and `--dms-get-model`, `--dms-get-revision`,
`--dms-get-manufacturer`) shows on the same modem, if qmicli is at hand.

1. **IDs**: `ubus call uqmid.modem.<name> dms_get_ids`. A GSM/LTE modem
   shows `imei` and usually `imeisv`; a modem with CDMA support may add
   `esn` and `meid`. `imei` is the same as `dms_get_imei` and `status`.
2. **Model, revision, manufacturer**: `dms_get_model`, `dms_get_revision`,
   `dms_get_manufacturer` each answer `{"value": ...}` with the same text
   that `ubus call uqmid.modem.<name> status` shows.
3. **Through uqmi**: `uqmi -s -d /dev/cdc-wdm0 --get-ids --get-model
   --get-revision --get-manufacturer` prints the same four answers, one per
   line.

## Phase 3: `phase3-proto`

Install the build with `/lib/netifd/proto/uqmid.sh`, `/lib/netifd/proto/qmi.sh`
from uqmid (not uqmi's), `/etc/hotplug.d/usbmisc/01-uqmid` and
`/etc/init.d/uqmid`. Keep a copy of `/etc/config/network`. Run
`logread -f` in a second shell for every step, and note any line from
`netifd` or `uqmid` that looks wrong. During all of these steps `pgrep uqmi`
must show nothing (`uqmid` only).

1. **Old config**: an interface with `option proto 'qmi'`, `device`,
   `apn` and `pincode` as the router had it with uqmi. `ifup wwan`; it comes
   up, `ifstatus wwan` shows `"up": true`, `wwan_4` gets an address by DHCP,
   and `ubus call uqmid list` shows the modem named `wwan`. Ping out.
2. **LuCI**: open the interface on LuCI's QMI page, change the APN, save and
   apply. The interface comes up with the new APN (`ubus call
   uqmid.modem.wwan status`).
3. **proto uqmid**: change the proto to `uqmid` and add `option roaming
   '0'`. `ifup wwan` brings it up the same way.
4. **IPv6**: `option pdptype 'ipv4v6'` and an APN with IPv6. `ifstatus
   wwan` shows the IPv6 address, and `ping -6` works. Then `option dhcpv6
   '1'`: `wwan_6` comes up. Note what the operator gives.
5. **Static IPv4**: `option dhcp '0'`. `ifstatus wwan` shows uqmid's
   address and the default route. Ping out.
6. **Teardown**: `ifdown wwan`. The modem stays in `ubus call uqmid list`,
   its `status` shows no session, and `ifup wwan` brings it up again.
7. **Wrong PIN**: only on a SIM with 3 PIN tries left. Set a wrong
   `pincode`, `ifup wwan`: `ifstatus wwan` shows `PIN_FAILED` within a
   minute and the interface does not retry. `uqmid.modem.wwan dump` shows 2
   tries. Put the right PIN back and `ifup wwan`; it comes up and the tries
   go back to 3.
8. **No SIM**: take the SIM out, `ifup wwan`: `SIM_ILLEGAL_STATE` after
   about 40 seconds (default `timeout` 10).
9. **Unplug and replug** (USB modems): unplug; the interface goes down and
   `ifstatus wwan` shows it unavailable. Plug in again; it comes up by
   itself. Do it with a `device` under `/dev/serial/by-id/` or a
   `/dev/cdc-wdm*` link too.
10. **Boot**: `reboot`. uqmid starts before netifd (`logread | grep -e uqmid
    -e netifd` order) and the interface comes up without an `ifup`.
11. **uqmid restart**: `kill $(pidof uqmid)`. procd starts uqmid again;
    `ifup wwan` brings the interface back. Note whether netifd brought it
    back by itself.
12. **wwan.sh**: a config with `option proto 'wwan'` on a QMI modem comes up
    through uqmid.
13. **delay**: `option delay '10'`: the interface comes up about 10 seconds
    later than without it.

## Phase 6: `phase6-pkg`

The router has upstream uqmi and a working `proto qmi` interface before
these cases; `docs/migration.md` has the commands.

1. **Upgrade in place**: install the `uqmid` and `uqmi` packages over
   upstream uqmi (opkg on OpenWrt 24.10 / ImmortalWrt 24.10). Expect
   `opkg list-installed uqmi` to show `2026.12.12-r1`, `pidof uqmid`
   to give a pid, and `/etc/rc.d/S*uqmid` to exist. Note any error the
   package manager prints.
2. **Old config**: without touching `/etc/config/network`, `ifup` the
   `proto qmi` interface. Expect it to come up through uqmid (`ubus call
   uqmid list` shows the modem `live`), the same addresses as before, and
   LuCI's interface page showing it as before.
3. **uqmi command**: `uqmi -d /dev/cdc-wdm0 --get-signal-info` and
   `--get-serving-system` print what upstream uqmi printed; two of them
   at once in two shells both answer; `--sync` is refused with its
   message; `pidof uqmid` is unchanged and the session stays up.
4. **Reboot**: after a reboot uqmid starts from its init script and the
   interface comes up without any manual step.
5. **Hot plug**: unplug and plug the modem (or reset its USB port); the
   interface comes back as in phase 1 case 10.
6. **Going back**: the steps of `docs/migration.md` back to upstream uqmi;
   `opkg list-installed uqmi` shows `2025.07.30~7914da43-r2`, `pidof uqmid`
   gives nothing, and the `proto qmi` interface comes up with upstream
   uqmi after `ifup`.

## Phase 4: `phase4-loc`

LOC and the `nmea` event (docs/ubus-api.md, service note `loc`). Do this
outdoors, or by a window, with the GNSS antenna connected if the modem has
one. Keep the positions out of any report: note only whether a fix came
and how long it took.

1. **Start**: `ubus listen uqmid.modem.<name>.nmea` in one shell, then
   `ubus call uqmid.modem.<name> loc_start`. Note the reply (no data, or
   an error such as `Not supported`) and whether `nmea` events arrive
   about once a second. Note the sentence types seen (`$GPGGA`, `$GPRMC`,
   `$GNGSA`, ...) and whether one indication carried several sentences
   (several events at the same moment).
2. **Interval**: `loc_start '{"interval_ms": "5000"}'` while it runs; the
   events slow down (or note that the modem keeps its own rate).
3. **Fix**: note how long until a `$GPGGA` with fix quality 1 or more.
4. **Stop**: `loc_stop`; the events stop within a few seconds. Then
   `loc_stop` again and note the reply.
5. **After a modem reset**: `loc_start`, then `dms_reset` or unplug and
   plug the modem; once the `state` event says it is back, no `nmea`
   events come until `loc_start` is called again.
6. **Data session**: with the interface up, `loc_start` and `loc_stop`
   leave the session up (`status` before and after).

## Phase 4: `phase4-sar`

SAR changes the modem's transmit power limits. Only on a router where the
owner accepts that, and put the state back to what step 1 read at the end.
Tested against the fake device only.

1. **Read**: `ubus call uqmid.modem.<name> sar_get_state`. Note the state.
   A modem without SAR answers `Not supported`: note the model and stop.
2. **Set and read back**: `sar_set_state '{"value": "1"}'`, then
   `sar_get_state` shows `1`. Note whether the modem refuses any state from
   1 to 8 (`Invalid argument` or another error) and which.
3. **Back**: `sar_set_state` with the state from step 1, and read it back.
4. **uqmi**: `uqmi -s -d /dev/cdc-wdm0 --sar-rf-get-state` gives the same
   state as step 3.
5. **Reconnect**: after `ifdown`/`ifup` of the interface and after a USB
   replug, note whether the state stayed or went back to 0 (the modem's
   behaviour, not uqmid's: uqmid never sets the state on its own).

## Phase 4: `phase4-nas`

The NAS methods beyond uqmi. Run each with the modem added and the SIM
registered; where qmicli is at hand (another router, or uqmid stopped),
compare with the qmicli command named. Note any reply that differs, any
field left out, and any `unknown`.

1. **Home network**: `nas_get_home_network`; compare `mcc`, `mnc` and
   `description` with `qmicli -d /dev/cdc-wdm0 --nas-get-home-network`. On
   a SIM with a three digit MNC, `includes_pcs_digit` is `true`.
2. **Operator name**: `nas_get_operator_name`; compare with
   `qmicli --nas-get-operator-name`. Note which of `spn`, `plmn_name`,
   `long_name`, `short_name` the modem sends, and whether the names show
   accented letters right (a UCS-2 or GSM coded name).
3. **RF band info**: `nas_get_rf_band_info` on LTE, and on 5G NR where the
   modem and the network have it; compare `band` and `channel` with
   `qmicli --nas-get-rf-band-info` and with `nas_get_lte_cphy_ca_info`.
   Note whether `bandwidth` shows (newer modems send it).
4. **System selection**: `nas_get_system_selection`; compare with
   `qmicli --nas-get-system-selection-preference` (mode preference, band
   preference, LTE bands, roaming, network selection). Note whether the
   modem sends the extended LTE band TLV (bands above 64 show then).
5. **LTE band lock**: note `lte_band_preference` first. Then
   `nas_set_system_selection '{"lte_bands": "<the band in use>"}'`,
   `nas_get_system_selection` shows only that band and the modem stays
   registered (`nas_get_serving_system`). Restore with
   `'{"lte_bands": "<the list noted first>"}'`. On a modem that knows band
   66 or 71: `'{"lte_bands": "<list>,66"}'` (sent in the extended TLV);
   note whether the modem accepts it or answers an error.
6. **Band preference**: note `band_preference`, set it back unchanged with
   `nas_set_system_selection '{"band_preference": "<the value noted>"}'`
   and check that nothing changes. Only if the owner wants to test it:
   remove one GSM band from the mask, check the get, then restore.
7. **5G NR band lock** (a 5G modem with a 5G SIM and network): note
   `nr5g_sa_band_preference` and `nr5g_nsa_band_preference` first and
   compare them with `qmicli --nas-get-system-selection-preference`
   ("NR5G SA band preference", "NR5G NSA band preference"); note whether
   the modem sends them at all. Then
   `nas_set_system_selection '{"nr5g_nsa_bands": "<the NR band in use>"}'`
   (NSA, with LTE anchor) or `nr5g_sa_bands` (SA): the get shows only that
   band and the modem stays on 5G NR (`nas_get_signal_info` type `5gnr` or
   both LTE and 5G NR). Restore with the lists noted first. Note whether
   the modem answers an error, and whether the lock takes effect at once
   or only after the modem is reset (`dms_reset`). Same through
   `uqmi -d /dev/cdc-wdm0 --nr5g-nsa-bands <band>`.

## Phase 3: `phase3-client`

The `uqmi` client on the router, with uqmid running and the modem added
(name `wwan`, device `/dev/cdc-wdm0`). Compare with what upstream uqmi
printed for the same commands on this modem, where there is a record.

1. **Same output**: `uqmi -s -d /dev/cdc-wdm0 --get-versions`,
   `--get-signal-info`, `--get-serving-system`, `--get-current-settings`,
   `--get-pin-status`, then the same without `-s` (indented). The output is
   what uqmi printed; exit code 0 (`echo $?`).
2. **Names**: `uqmi -s -d wwan --get-imei` and through a symlink to the
   device give the same answer.
3. **Data session refused**: `uqmi -d /dev/cdc-wdm0 --stop-network
   0xffffffff` prints the refusal, exit 255, and the
   connection stays up (`ubus call uqmid.modem.wwan status`).
4. **Not opened**: `strace -f -e trace=open,openat uqmi -s -d
   /dev/cdc-wdm0 --get-versions` (if strace is installed) shows no open of
   `/dev/cdc-wdm0`.
5. **uqmid stopped**: `/etc/init.d/uqmid stop`, then `uqmi -d /dev/cdc-wdm0
   --get-versions` prints `Failed to connect to uqmid`, exit 2, at once.
   Start uqmid again.
6. **Scan**: `time uqmi -s -d /dev/cdc-wdm0 --network-scan` finishes and
   prints the networks, or `Request timed out` within about 32 seconds.

## Fixes of the 2026-12-12 test: `hwtest-fixes`

The findings of the first hardware test (ImmortalWrt 25.12.2, DW5821E):
a mode change left the interface on the old address, `ifup` on a live
interface gave `wwan_4` no address, and every QMI message was in the log.
Install the 2026.12.12 packages (with `/lib/netifd/uqmid-watch.sh`), bring
`wwan` up as in `phase3-proto` (default `dhcp`), and keep `logread -f` and
`ubus listen 'uqmid.*'` open.

1. **Mode change**: note `ubus call uqmid.modem.wwan status` (`session`,
   `ipv4.address`) and `ifstatus wwan_4` (address). Then `uqmi -d
   /dev/cdc-wdm0 --set-network-modes lte` (or `--set-network-modes
   lte,5gnr` back and forth). Wait 60 seconds. Note any `the modem changed
   the session settings` line and `session` events. Then check:
   `ubus call uqmid.modem.wwan wds_get_current_settings` and
   `status` give the same IPv4 address; `ifstatus wwan_4` has that
   address's network (the DHCP lease of the new session); `ping -c 3 -I
   wwan0 1.1.1.1` and `ping -c 3 openwrt.org` work. If the address did not
   change, note it and repeat with another mode (`umts`, then back).
2. **No indication**: if the modem sends no indication for the change
   (no `serving_system` or `packet_service` event in step 1), the check
   every 30 seconds must still find it: the interface is restarted within
   about 40 seconds. Note how long it took (`logread` times of the
   `changed the session settings` line and of netifd's `wwan` restart).
3. **ifup on a live interface**: with the interface up, `ifup wwan`.
   `ifstatus wwan_4` gets an address within about 30 seconds, data flows,
   and `status` shows `session` one higher. Do it twice in a row.
4. **Reconnect by uqmid**: with the interface up, take the antenna off
   (or move the modem out of coverage) until the `packet_service` event
   says `connected: false`, then put it back. When uqmid has started the
   session again (`session` event with `started`), netifd restarts the
   interface by itself and `wwan_4` gets a new lease. Note the time from
   the event to the new lease.
5. **Log**: after steps 1 to 4, `logread -e uqmid | grep -c -e "Transmit
   message" -e "Process message" -e "Received Event"` gives 0, while state
   changes (`state_chg to`) and errors are still there. Then `touch
   /etc/config/uqmid; uci set
   uqmid.main=uqmid; uci set uqmid.main.debug=1; uci commit uqmid;
   /etc/init.d/uqmid restart; ifup wwan`: the per-message lines are back.
   Set it back with `uci delete uqmid.main; uci commit uqmid;
   /etc/init.d/uqmid restart; ifup wwan`.
6. **Teardown message**: `ifdown wwan` still logs `notify_proto ...
   (Permission denied)` once, as upstream `qmi.sh` does (netifd refuses
   updates during a teardown); note any other error.
7. **Network time**: `ubus call uqmid.modem.wwan nas_get_network_time`
   and `uqmi -s -d /dev/cdc-wdm0 --get-network-time` give the same. If
   qmicli is installed, compare with `qmicli -d /dev/cdc-wdm0
   --nas-get-network-time` while uqmid is stopped (`/etc/init.d/uqmid
   stop`, since qmicli opens the device; start it again after). The date
   and time are UTC; `timezone_offset` is in minutes (420 for UTC+7). Note
   whether the modem sends `3gpp` at all.

## Fixes of the 2026-12-12 dual-stack test: `ipv6-prefix-session`

On the DW5821E with release 2026.12.12, a dual-stack session restarted
`wwan` every 10 to 30 seconds: every WDS "get current settings" answer gave
the IPv6 session the same /64 with a new interface identifier and gateway,
and uqmid counted each as a new session (`session` went from 1 to 17 in 6
minutes, `ifstatus wwan_4` uptime never passed 13 seconds). From release
2026.12.13 only a new IPv6 prefix or prefix length is a new session.
Install the 2026.12.13 packages, set `option pdptype 'ipv4v6'` on `wwan`
with an APN that gives IPv6, `ifup wwan`, and keep `logread -f` open.

1. **Dual-stack session stays**: once `wwan_4` has its address, note
   `ubus call uqmid.modem.wwan status` (`session`, `ipv6.address`) and the
   `uptime` of `ifstatus wwan_4`. Watch both for 3 minutes, for example
   `for i in $(seq 18); do ubus call uqmid.modem.wwan status | jsonfilter
   -e @.session -e @.ipv6.address; ifstatus wwan_4 | jsonfilter -e
   @.uptime; sleep 10; done`. Neither may reset: `session` stays the same,
   the `wwan_4` uptime grows to about 180 seconds, `ipv6.address` stays
   the same, and the log has no `the modem changed the session settings`
   line and no netifd restart of `wwan`. `ip -6 addr show dev wwan0`
   keeps the same address, and `ping -c 3 -I wwan0 1.1.1.1` and `ping -6
   -c 3 openwrt.org` work at the end.
2. **What the modem gives**: during step 1, `uqmi -s -d /dev/cdc-wdm0
   --set-ip-family ipv6 --get-current-settings` a few times. Note whether
   the IPv6 address and gateway change between calls while `status` keeps
   the first ones.

## Reconnect and the new session in place: `reconnect-on-register`, `session-in-place`

From release 2026.12.14 a reconnect that waits for its backoff starts as
soon as the modem registers again after it said it was not registered.
From the release after it, the watch hands a new session's addresses on
without restarting the interface, and wakes on uqmid's events. Install the
packages, `ifup wwan` (dual-stack as above), and keep `logread -f` open.

1. **Radio off and on**: `ubus call uqmid.modem.wwan dms_set_operating_mode
   '{"value":"low_power"}'`, wait 60 seconds, then the same with
   `"online"`. The log has "Registered again, reconnecting now" within a
   few seconds of the modem registering, then "wwan has a new session (1 ->
   2), addresses updated" from netifd's `wwan`, not "restarting it".
   `ifstatus wwan` keeps its uptime; `ifstatus wwan_4` has the address of
   `ubus call uqmid.modem.wwan status` within 2 seconds of the session
   starting, and `ping -c 3 -I wwan0 1.1.1.1` works.
2. **Mode change**: `uqmi -d /dev/cdc-wdm0 --set-network-modes lte`, then
   `--set-network-modes umts,lte` (or what the router had before). Each
   gives a new session with a new address, updated in place as in 1;
   `wwan` keeps its uptime over both. `ip -6 addr show dev wwan0 scope
   global` has one address, the one in `status`, and `ping -6 -c 3
   openwrt.org` works.
3. **The watch goes with the interface**: `ifdown wwan`; `ps w | grep -E
   'uqmid-watch|ubus listen'` shows nothing and `/var/run/uqmid/` has no
   `wwan.watch.*` fifo.

Results of the router test (MangoPi M28C, DW5821E, 2026-12-12 19:31, the
scripts of this branch on the 2026.12.14 packages):

| case | result |
|---|---|
| radio off 20 s, on | new session at once ("Registered again"), lease via udhcpc USR2/USR1 within the second, "(5 -> 6), addresses updated", no restart |
| mode `lte` | "(6 -> 7), addresses updated" 4 s after the mode change, `wwan` uptime 101 -> 119 s |
| mode `umts,lte` | "(7 -> 8), addresses updated", `wwan` uptime on to 244 s |
| IPv6 after them | one global address, the one in `status`, default route via the new gateway, IPv4 and IPv6 http 204 |
| `ifdown wwan` | no watch, no listener, no fifo left |

A netifd `renew` alone did not work on this modem: udhcpc sent the renew
to the old server and broadcast it twice without an answer, and the watch
restarted the interface after 6 seconds. A fresh discover was answered at
once.
