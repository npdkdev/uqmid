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
