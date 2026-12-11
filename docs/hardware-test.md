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
   the session still comes up with the configured PDP type (uqmid sets the
   family again before it starts a bearer). Known difference from uqmi,
   see docs/ubus-api.md, Service `wds`.
8. **Bind mux**: only on a modem with QMAP and uqmid set up for it: note
   whether `wds_bind_mux '{"value": "1", "endpoint_type": "hsusb",
   "endpoint_iface": "4"}'` is accepted (interface number from
   `/sys/class/net/<wwan>/device/bInterfaceNumber`).
9. **Refused**: `ubus call uqmid.modem.<name> uqmi '{"args":
   ["--start-network", "--apn", "x"]}'` answers `ok` false with the
   refusal and the session is not touched.
