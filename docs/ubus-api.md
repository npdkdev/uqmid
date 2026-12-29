# uqmid ubus API

This file is the contract between uqmid, the `uqmi` client, the netifd
protocol handler and other users such as OneManager. Method names and JSON
fields are defined here first; code follows this file, not the other way
round. `tests/test_api_doc.py` checks that the per-command table below matches
the uqmi command table in `uqmi/commands*.h`.

Every reply example below uses made-up values.

## Conventions

- Objects: `uqmid` for the daemon, `uqmid.modem.<name>` for each modem.
  `<name>` is the name given to `add_modem` (the netifd interface name when
  added by the protocol handler).
- Every method answers within its timeout. A method that talks to the modem
  takes an optional `timeout_ms` argument. The default is 5000 ms,
  30000 ms for `nas_network_scan`. The largest accepted value is 120000 ms.
- Errors: the ubus status code is not 0 and the reply, when there is one, is
  `{"error": "<text>"}`. The texts for QMI errors are the strings uqmi prints
  (`"Not supported"`, `"UIM uninitialized"`, ...), from
  `qmi_get_error_str()`, because scripts grep for them.

| ubus status | when | `error` |
|---|---|---|
| `INVALID_ARGUMENT` (2) | missing or bad argument, or uqmi's own argument check failed | uqmi's text, e.g. `"Invalid argument"`, or a uqmid text |
| `NOT_FOUND` (4) | unknown modem | none |
| `NOT_SUPPORTED` (8) | method refused by policy (see "Refused uqmi commands") | `"Refused by uqmid: ..."` |
| `UNKNOWN_ERROR` (9) | the modem answered with a QMI error | uqmi's text, e.g. `"Not supported"` |
| `TIMEOUT` (7) | no answer within `timeout_ms` | `"Request timed out"` |
| `CONNECTION_FAILED` (10) | the modem is `gone` or `unresponsive` | `"Modem not available"` |
| `UNKNOWN_ERROR` (9) | more than 32 uqmi runs are waiting (see "Runs") | `"Too many requests"` |
| `UNKNOWN_ERROR` (9) | the answer does not fit uqmi's parse buffer (see "Argument errors") | `"Answer too large"` |

- Runs: a per-command method call or a `uqmi` call is one run. uqmid runs
  one at a time, over all modems, in the order the calls came in, because
  the uqmi command code keeps its option values in statics. Before each run
  those statics are reset to their start values, so nothing carries over
  from one call to the next, as with a new uqmi process. At most 32 runs
  wait; a call beyond that is answered at once with `"Too many requests"`.
  `timeout_ms` counts from the start of the run, not from the call.

- Clients: uqmid holds one client id per QMI service and uses it for its own
  state machines and for the per-command methods. For WDS it holds one more
  client per IP family that carries the data session; those are never used
  by any method in this file, so no method can disturb the data session.
- Client state: a few uqmi commands change the client they are sent on
  (`--set-ip-family`, `--bind-mux`, `--reset-wds`,
  `--reset-dms`, and `--uim-channel-open`, whose channel belongs to the
  client). uqmi sent
  them on a client of its own that was released when uqmi exited. A run
  (see "Runs") with such a command therefore gets a new client of that
  service for all its steps of that service, released when the run ends;
  the next call is back on uqmid's client with nothing changed. So
  `uqmi --set-ip-family ipv6 --get-current-settings` gives the IPv6
  settings, and a later `wds_get_current_settings` the IPv4 ones, as with
  uqmi.

## Object `uqmid`

### `add_modem`

Opens the device and starts the modem state machine. Arguments:
`name` (string, required), `device` (string, required, e.g.
`/dev/cdc-wdm0`), `driver` (`"qmi"`, the default; `"mbim"`, QMI over
MBIM, is not supported yet and returns `NOT_SUPPORTED`).

```
ubus call uqmid add_modem '{"name": "wwan", "device": "/dev/cdc-wdm0"}'
```
Reply: none, status 0. Status `INVALID_ARGUMENT` when a modem with that
name exists, an argument is missing, or the name is not 1 to 64
printable characters without blanks and without any of
`. , {}[]()<>|~\^`'"?=;/+*&%$#!` (it becomes part of the ubus object
name). Status `UNKNOWN_ERROR` when the device cannot be opened.

### `remove_modem`

Arguments: `name`. Brings the data session down, releases all client ids,
closes the device and removes the ubus object.

```
ubus call uqmid remove_modem '{"name": "wwan"}'
```
Reply: none.

### `list`

No arguments.

```
ubus call uqmid list
{
	"modems": [
		{ "name": "wwan", "device": "/dev/cdc-wdm0", "state": "live" }
	]
}
```

`state` is one of the modem states in "States" below.

### `enable_gsmtap`, `disable_gsmtap`

`enable_gsmtap{target}` sends a copy of every QMI message to `target`
(default `127.0.0.1`) as GSMTAP over UDP. `disable_gsmtap` stops it.

```
ubus call uqmid enable_gsmtap '{"target": "192.0.2.10"}'
```
Reply: none.

### `restart`, `reload`

Kept from upstream uqmid. No arguments, no reply.

## Object `uqmid.modem.<name>`

### States

`state` strings used in `list`, `dump`, `status` and the `state` event:

| state | meaning |
|---|---|
| `unconfigured` | just added, before the device is opened |
| `resync` | CTL sync after open, after a device came back or after requests timed out |
| `get_version`, `get_model` | reading device information |
| `poweroff` | radio off, waiting for `configure` and `up` |
| `wait_uim` | waiting for the SIM |
| `configure_modem`, `configure_kernel` | setting data format |
| `poweron`, `netsearch` | radio on, waiting for registration |
| `registered` | registered, no data session |
| `start_iface` | data session coming up |
| `live` | data session up |
| `reregister` | `reregister` detached the modem; attaching again (at most 16 seconds, then the radio goes off and on); then `registered` |
| `stop_iface` | `down` sent the stop of the session, waiting for the modem's answer (at most 10 seconds); then `registered` |
| `failed` | gave up, see `reason` / `last_error` |
| `destroy` | being removed |
| `gone` | the device node went away; uqmid looks for it every second and starts over with `resync` when it is back as a QMI node (its USB interface bound to `qmi_wwan`; a node bound to another driver, such as `cdc_mbim` after the modem moved to MBIM, is left alone and logged once) |
| `unresponsive` | the node exists but the modem does not answer the CTL sync; uqmid tries `resync` again every 30 seconds |

Three requests to one service timing out in a row make uqmid `resync` the
modem. While the modem is in `resync` or `unresponsive`, calls that need the
modem fail with TIMEOUT; while it is `gone`, with CONNECTION_FAILED. The
modem object stays on ubus in both cases.

`reason` in the `state` event (and `last_error` in `status`) says why the
modem is in its state: `"Device removed"` for `gone`, `"Modem does not
answer"` for `unresponsive`, the failure for `failed`, and `""` once the
modem answers again.

`dump` keeps the existing `state` (number) and `state_name` (upper case FSM
name) fields; the strings above are the lower case FSM names.

### `configure`

Sets the connection parameters. All arguments are optional strings unless
noted; a missing one keeps its previous value, an empty string clears it.
The names are the UCI options of `proto qmi`.

| argument | meaning |
|---|---|
| `apn` | APN |
| `username`, `password` | credentials |
| `pin` (alias `pincode`), `puk` | SIM PIN and PUK |
| `pdptype` | `ipv4` (default), `ipv6`, `ipv4v6` |
| `roaming` (bool) | allow data while roaming (default true) |
| `autoconnect` (bool) | reconnect with backoff after a drop (default true) |
| `mtu` (int) | MTU for the network interface |
| `v6apn` | APN for the IPv6 session (default: `apn`) |
| `auth` | `none`, `pap`, `chap` or `both` (case ignored, as uqmi `--auth-type`); not set: none is sent and the modem's default applies |
| `profile` | 3GPP profile index (1 to 255) to start the session with; not set: the modem's first 3GPP profile, written by uqmid |
| `v6profile` | profile index for the IPv6 session (default: `profile`) |
| `modes` | network modes, comma separated, the words of `--set-network-modes`: `all`, `lte`, `umts`, `gsm`, `cdma`, `td-scdma`, `5gnr`; not set: the modem's modes stay |
| `plmn` | `MCCMNC` (5 or 6 digits) to register to manually; `""` or `"0"` (the `qmi.sh` word) for automatic selection; never given: the selection stays as it is |
| `timeout` (int) | seconds to wait for registration before `failed`, at most 86400; `0` (default): no limit |

A value of the wrong form (an unknown `auth` or `modes` word, a profile
outside 1 to 255, a `plmn` that is not 5 or 6 digits, an APN over 100 bytes
(3GPP TS 23.003), a username or password over 255 bytes) fails the call
with `INVALID_ARGUMENT` and changes nothing.

How `up` uses them, in this order (as `qmi.sh` does with uqmi):

1. Profiles. A family uses its configured profile as the modem keeps it.
   When a family that the `pdptype` asks for has no configured profile,
   uqmid reads the 3GPP profile list and writes into the first profile the
   APN of that family, `pdptype`, `username`, `password`, `auth` and
   `roaming`; when every family has a configured profile, no profile is
   read or written. `roaming` therefore applies only through the profile
   uqmid writes. No APN is written as an empty one (as `qmi.sh` does with
   `--apn ""`), so the network picks it; the profile's old APN would be
   used otherwise, since start network then names none. The profile is
   written once when the modem is brought up, and again before the
   sessions of the next `up` when `configure` changed one of these values
   since: the modem refuses a family the profile does not have
   (`IP version mismatch`). An `up` with the same values writes nothing.
   When `configure` took the APN out of the profile, that `up` also has the
   radio off and on around the profile (the bring-up from `poweroff`, so
   the modem registers again): the network gives its own APN when the
   modem attaches, and a DW5821E that stayed attached refused every start
   network (verbose reason 2/242, null APN disallowed; 2026-12-26). A new
   named APN or IP type leaves the radio on.
2. Network modes (state `poweron`): set system selection preference with
   the mode preference. A refusal is logged and uqmid goes on, as `qmi.sh`
   does.
3. PLMN (state `poweron`): uqmid reads the system selection preference and
   sets the network selection only when it differs (automatic, or manual
   with another MCC, MNC or 3-digit MNC). A 6-digit `plmn` also sends the
   "MNC includes PCS digit" TLV, which uqmi does not. A refusal puts the
   modem in `failed` with `last_error` `"Unable to set PLMN"` (`qmi.sh`:
   `PLMN_FAILED`).
4. Registration (state `netsearch`): with a `timeout`, a modem that is
   still not registered after searching that many seconds while `up` asks
   for a session (counted from `up`, as `qmi.sh` counts from `ifup`, in the
   5-second steps of the registration check) goes `failed` with
   `last_error` `"Network registration failed"` (`qmi.sh`:
   `NETWORK_REGISTRATION_FAILED`). `qmi.sh` waits 10
   seconds when the option is empty; the protocol handler passes that
   default, the daemon's default is no limit.
5. Start network, per family: the family's profile (configured, or the one
   uqmid wrote), the family's APN when there is one, `auth` when set,
   `username` and `password` when set, and the IP family.

```
ubus call uqmid.modem.wwan configure '{"apn": "internet.example", "pdptype": "ipv4v6"}'
```
Reply: none. `configure` only stores the values: it does not power the
radio on or start a session. Calling it while the session is up does not
drop it; the new values apply at the next `up`.

PIN and PUK: uqmid enters a configured PIN once, and only while the SIM
has at least 2 tries left; a wrong PIN is not entered again. With a PUK
and a PIN it unblocks the SIM and sets that PIN as the new one, also only
with at least 2 PUK tries left. A SIM that waits for a PIN or PUK tries
again when `configure` gives a new `pin`, `pincode` or `puk`.

SIM card: when the card is absent, in error, or its application is in the
illegal state, uqmid powers the SIM slot (slot 1) off, waits 3 seconds,
powers it on, waits 5 seconds and reads the card again, as `qmi.sh` does.
It does this once per check: the SIM is then reported `absent` (or
`error`) until the modem reports a card change, or until the next `up`,
which checks the card again with one more power cycle. uqmid registers for
the UIM card status indication, so a card that is removed or inserted is
read again without a call. While the modem waits for the SIM,
`last_error` says why: `"No SIM"`, `"SIM error"`, `"PIN required"` or
`"PUK required"`; it is cleared when the SIM is ready.

### `up`, `down`

`up` starts the data session (what `ifup` does through the protocol
handler); `down` stops it and keeps the modem registered. No arguments
except `timeout_ms`. They return once the request is accepted; progress is
reported by `status` and the `state`, `packet_service` and `session`
events.

```
ubus call uqmid.modem.wwan up
```
Reply: none. `up` fails with `INVALID_ARGUMENT` before the first
`configure` and with `CONNECTION_FAILED` while the modem is `gone`. `down`
always succeeds; it also cancels a pending reconnect. `up` while the modem
is `failed` starts it over from `resync`, as an `ifup` runs `qmi.sh` from
the start.

`down` while `live` goes to `stop_iface` until the modem answered the
stop, and from there to `registered`. An `up` that comes before that (an
`ifup` on a live interface: netifd runs the teardown and the setup right
after it) starts a new session once the old one is stopped; `status` does
not say `live` in between, so the setup never takes the old session.

`up` is remembered: when the session cannot start or the network drops it,
uqmid starts it again after 1, 2, 4, ... seconds (at most 64) while
`autoconnect` is true. With `autoconnect` false the modem stays
`registered` with `last_error` set (`"Connection lost"` after a drop) until
the next `up`.

### `reregister`

Registers with the network again while the radio stays on: the modem
detaches (QMI NAS "Attach Detach") and attaches again, and uqmid starts the
data session as soon as it is attached. The registration, the session and
the addresses are new. Without `up` only the registration is new. No
arguments.

```
ubus call uqmid.modem.wwan reregister
```
Reply: none, once the modem answered the detach. It fails with
`INVALID_ARGUMENT` while the modem is not registered (`status` says none of
`registered`, `start_iface`, `live`), with `NOT_SUPPORTED` when the modem
does not know the message and `UNKNOWN_ERROR` when it refuses it (the session
stays as it is), and with `CONNECTION_FAILED` while it is `gone`. `TIMEOUT`
means that the modem did not answer; uqmid sees to it that it is attached
all the same.

A detached modem does not attach by itself. An attach that the modem refuses
is sent again every second. When the modem is not attached after 8 seconds
uqmid asks once more, and after 16 seconds it takes the radio off and on.

### `renew`

Starts a new data connection, with new addresses, while the modem stays
registered. No arguments. It is the fast way to a new connection: on a
DW5821E IPv4 is out for about a second, with `reregister` for 3 seconds.

`down` and `up` alone do not give one everywhere: a modem keeps the
connection it registered with, and hands the same one with the same
addresses to the next session that asks for the same APN. `renew` asks for
the APN under its full name. An APN is the configured name, and the same
name with the operator identifier of the card's home network behind it (3GPP
TS 23.003, 9.1: `internet.mnc001.mcc001.gprs` for `internet`). For the
network they are one APN, for the modem they are two. The modem registers
with the configured name, and keeps that connection beside the new one; from
the first `renew` on every session uses the full name, and its connection
ends with it. A network that allows one connection per APN can refuse that.
Going back to the configured name gives the connection of the registration
again, as old as that is. `configure` with another APN, another card and a
bring-up of the modem go back to the configured name.

```
ubus call uqmid.modem.wwan renew
```
Reply: none, once the old session is being stopped; the `session` event says
that the new one is up. The address in `status` tells whether the
connection is a new one. A network that does not know the full name refuses
the start: uqmid then starts the session with the configured name at once,
and later calls fail with `NOT_SUPPORTED` until the card, the APN or the
modem's bring-up changes. Other errors, all with the session left as it is:
`INVALID_ARGUMENT` without a session (`status` does not say `live`),
`NOT_SUPPORTED` also when no APN is configured, when it is a full name
already, or when it is too long for one, `UNKNOWN_ERROR` when the modem does
not tell the home network, and `TIMEOUT` or `CONNECTION_FAILED` as elsewhere.
Use `reregister` then.

### `status`

No arguments. The data session as the protocol handler needs it.

```
ubus call uqmid.modem.wwan status
{
	"name": "wwan",
	"state": "live",
	"connected": true,
	"ifname": "wwan0",
	"data_format": "raw-ip",
	"mux_id": 0,
	"uptime": 3600,
	"last_error": "",
	"session": 1,
	"ipv4": {
		"address": "192.0.2.20",
		"prefix": 30,
		"gateway": "192.0.2.21",
		"dns": [ "192.0.2.53", "198.51.100.53" ],
		"mtu": 1500
	},
	"ipv6": {
		"address": "2001:db8:1::20",
		"prefix": 64,
		"gateway": "2001:db8:1::1",
		"dns": [ "2001:db8::53" ],
		"mtu": 1500
	}
}
```

`ipv4` and `ipv6` are present only for families that are up and whose
addresses the modem reported; `connected` is true when at least one is.
After the session starts, `live` comes first and `connected` only once uqmid
has read the addresses of every family (WDS "get current settings"); wait
for both.

`session` counts the sessions since the modem was added, starting at 1. It
goes up with every session uqmid starts (after a drop too) and whenever the
modem itself set the session up again with other settings: while `live`,
uqmid reads the current settings again 3 seconds after a NAS serving
system indication or a WDS packet service "connected" indication, and every
30 seconds, and a new address, prefix, gateway or DNS server is a new
session (logged as `the modem changed the session settings`; the `session`
event is sent). For IPv6 only a new prefix (the address masked to its
prefix length) or prefix length is a new session: some modems (DW5821E)
answer with the same /64 and a new interface identifier and gateway every
time. While the prefix stays, `status` keeps the IPv6 address, gateway and
DNS of the session's start, as handed to netifd. A session number other than the one handed to netifd means
the interface needs the new settings; the protocol handler restarts it
(docs/proto.md). A modem that answers this check with an error has no
session: uqmid starts one again (`last_error` `"Failed to get the current
settings"`); a check without answer is left for the next one.

With `pdptype` `ipv4v6` uqmid runs one session per family, IPv4 on its
main WDS client and IPv6 on a second one. The modem goes `live` when at
least one family started. A family that was refused because the modem had no
service yet (verbose reason 3/2001) while the other one came up is started
again, up to 3 times, before that. Any other family that did not start stays
down until the next start and `last_error` names it (`"IPv6: Call failed"`). When the
network drops either family, both are stopped and started again as one
session (reconnect rules under `up`, `down`). `uptime` is
seconds since the session came up. `last_error` is the last QMI error text
or a uqmid reason (`"No SIM"`, `"Registration timeout"`, ...).

### `dump`

Existing method, fields kept as they are:

```
ubus call uqmid.modem.wwan dump
{
	"name": "wwan",
	"device": "/dev/cdc-wdm0",
	"state": 9,
	"state_name": "LIVE",
	"manufactor": "Example Inc",
	"model": "EX100",
	"rev": "1.0.0",
	"imei": "490154203237518",
	"imeisv": "01",
	"meid": "",
	"imsi": "001010000000001",
	"iccid": "8988211000000000001",
	"config_apn": "internet.example",
	"roaming": true,
	"ipv4_addr": "192.0.2.20",
	"ipv4_netmask": "255.255.255.252",
	"ipv4_gateway": "192.0.2.21",
	"ipv6": "",
	"dns1": "192.0.2.53",
	"dns2": "198.51.100.53",
	"sim_state": 2,
	"sim_state_name": "READY",
	"sim_use_upin": false,
	"sim_pin_retries": 3,
	"sim_puk_retries": 10
}
```

### `opmode`

Existing method. Reply `{"opmode": <int>}` or, when the modem answers with an
error, `{"operror": <int>}` (the QMI error code). When the modem does not
answer, or the modem is in `resync` or `unresponsive`, the call fails with
TIMEOUT; when the modem is `gone`, with CONNECTION_FAILED; when uqmid has no
DMS client, with UNKNOWN_ERROR. None of these send a reply body.

### `networkstatus`

Existing method. Asks the modem for the serving system and updates the
cached state. No reply. Fails like `opmode` when the modem is `gone`,
`resync` or `unresponsive`.

### `remove`

Same as `uqmid remove_modem` for this modem.

### Per-command methods

There is one method per uqmi command. The method runs exactly the code uqmi
runs for that command and returns the JSON that `uqmi -s` prints for it:

- the uqmi option value is passed as `value` (string);
- the uqmi options that only set parameters (`--apn`, `--pin`,
  `--uim-slot`, ...) are passed as arguments named after the long option with
  `-` replaced by `_`; options without a value are bools;
- `timeout_ms` as above.

A result that uqmi prints as a JSON object is the reply as it is. A result
that uqmi prints as a named member (`"name": value`) is the reply
`{"name": value}`. A result that uqmi prints as a bare string, number or
array is wrapped as `{"value": ...}`. A command that prints nothing replies
with no data.

Argument errors, before anything is sent:

- a method that takes a value, called without `value`: `INVALID_ARGUMENT`,
  `{"error": "Missing argument 'value'"}`;
- an argument that the method does not take, or of the wrong type (every
  argument is a string except bools and `timeout_ms`): `INVALID_ARGUMENT`,
  no data;
- a value that uqmi's own check refuses: `INVALID_ARGUMENT` with uqmi's
  text, e.g. `{"error": "Invalid mode (modes: 802.3, raw-ip)"}`;
- a string argument longer than 4096 bytes: `INVALID_ARGUMENT`,
  `{"error": "Invalid argument"}`, checked before the run is queued. The
  `uqmi` method answers `ok` false with `"Invalid argument"` as the only
  entry. The longest uqmi argument is an APDU of 2048 hex digits;
- a request that does not fit in uqmi's message buffers (the data of one
  field beyond 2048 bytes, or the whole request beyond 4096 bytes):
  `INVALID_ARGUMENT`, `{"error": "Invalid argument"}` (the `uqmi` method:
  `ok` false, `"Invalid argument"` as the step's entry), and nothing is
  sent. Upstream uqmi aborted.

An answer with more data than uqmi's 2048 byte parse buffer holds (its
strings and lists together) fails with `UNKNOWN_ERROR`,
`{"error": "Answer too large"}` (the `uqmi` method: `ok` false,
`"Answer too large"` as the step's entry). Upstream uqmi aborted.

```
ubus call uqmid.modem.wwan nas_get_signal_info
{
	"type": "lte",
	"rssi": -67,
	"rsrq": -9,
	"rsrp": -95,
	"snr": 12.4
}

ubus call uqmid.modem.wwan dms_get_imei
{ "value": "490154203237518" }

ubus call uqmid.modem.wwan wds_get_profile_list '{"value": "3gpp"}'
{
	"profiles": [ ... ]
}

ubus call uqmid.modem.wwan dms_change_pin1 '{"pin": "1111", "new_pin": "2222"}'
(no reply)

ubus call uqmid.modem.wwan nas_set_system_selection '{"set_network_modes": "lte,umts"}'
(no reply)

ubus call uqmid.modem.wwan dms_get_msisdn
Command failed: Unknown error
{ "error": "Not supported" }
```

`nas_set_system_selection` is uqmi's hidden `--__set-system-selection` step:
it takes `set_network_modes`, `set_network_preference` and
`set_network_roaming` (at least one) and sends one "set system selection
preference" request, as uqmi does for any combination of those options.
Called without any of them it answers `INVALID_ARGUMENT`,
`{"error": "Missing argument"}`. The same holds for any later hidden step
(an option name starting with `__`): it runs only when an option asked for
it.

The table below is generated by `scripts/uqmi-commands.py --markdown`.

<!-- BEGIN uqmi-commands -->
| ubus method | uqmi option | `value` |
|---|---|---|
| `ctl_version` | `--get-versions` | - |
| `ctl_set_data_format` | `--set-data-format` | required |
| `wds_get_packet_service_status` | `--get-data-status` | - |
| `wds_set_ip_family` | `--set-ip-family` | required |
| `wds_reset` | `--reset-wds` | - |
| `wds_get_profile_settings` | `--get-profile-settings` | required |
| `wds_set_default_profile` | `--set-default-profile` | required |
| `wds_get_default_profile` | `--get-default-profile` | required |
| `wds_get_profile_list` | `--get-profile-list` | required |
| `wds_create_profile` | `--create-profile` | required |
| `wds_modify_profile` | `--modify-profile` | required |
| `wds_delete_profile` | `--delete-profile` | required |
| `wds_get_current_settings` | `--get-current-settings` | - |
| `wds_bind_mux` | `--bind-mux` | required |
| `wds_set_lte_attach_pdn` | `--lte-attach-pdn` | required |
| `dms_get_capabilities` | `--get-capabilities` | - |
| `dms_get_pin_status` | `--get-pin-status` | - |
| `dms_verify_pin1` | `--verify-pin1` | required |
| `dms_verify_pin2` | `--verify-pin2` | required |
| `dms_set_pin1_protection` | `--set-pin1-protection` | required |
| `dms_set_pin2_protection` | `--set-pin2-protection` | required |
| `dms_change_pin1` | `--change-pin1` | - |
| `dms_change_pin2` | `--change-pin2` | - |
| `dms_unblock_pin1` | `--unblock-pin1` | - |
| `dms_unblock_pin2` | `--unblock-pin2` | - |
| `dms_get_iccid` | `--get-iccid` | - |
| `dms_get_imsi` | `--get-imsi` | - |
| `dms_get_imei` | `--get-imei` | - |
| `dms_get_msisdn` | `--get-msisdn` | - |
| `dms_get_ids` | `--get-ids` | - |
| `dms_get_model` | `--get-model` | - |
| `dms_get_revision` | `--get-revision` | - |
| `dms_get_manufacturer` | `--get-manufacturer` | - |
| `dms_get_operating_mode` | `--get-device-operating-mode` | - |
| `dms_set_operating_mode` | `--set-device-operating-mode` | required |
| `dms_reset` | `--reset-dms` | - |
| `dms_set_fcc_authentication` | `--fcc-auth` | - |
| `nas_set_system_selection` | `--__set-system-selection` | - |
| `nas_initiate_network_register` | `--network-register` | - |
| `nas_set_plmn` | `--set-plmn` | - |
| `nas_get_plmn` | `--get-plmn` | - |
| `nas_network_scan` | `--network-scan` | - |
| `nas_get_signal_info` | `--get-signal-info` | - |
| `nas_get_serving_system` | `--get-serving-system` | - |
| `nas_get_system_info` | `--get-system-info` | - |
| `nas_get_lte_cphy_ca_info` | `--get-lte-cphy-ca-info` | - |
| `nas_get_cell_location_info` | `--get-cell-location-info` | - |
| `nas_get_tx_rx_info` | `--get-tx-rx-info` | required |
| `nas_get_home_network` | `--get-home-network` | - |
| `nas_get_network_time` | `--get-network-time` | - |
| `nas_get_operator_name` | `--get-operator-name` | - |
| `nas_get_rf_band_info` | `--get-rf-band-info` | - |
| `nas_get_system_selection` | `--get-system-selection` | - |
| `wms_list_messages` | `--list-messages` | - |
| `wms_delete_message` | `--delete-message` | required |
| `wms_get_message` | `--get-message` | required |
| `wms_get_raw_message` | `--get-raw-message` | required |
| `wms_send_message` | `--send-message` | required |
| `wda_set_data_format` | `--wda-set-data-format` | required |
| `wda_get_data_format` | `--wda-get-data-format` | - |
| `uim_verify_pin1` | `--uim-verify-pin1` | required |
| `uim_verify_pin2` | `--uim-verify-pin2` | required |
| `uim_get_sim_state` | `--uim-get-sim-state` | - |
| `uim_power_off` | `--uim-power-off` | - |
| `uim_power_on` | `--uim-power-on` | - |
| `uim_open_logical_channel` | `--uim-channel-open` | required |
| `uim_close_logical_channel` | `--uim-channel-close` | - |
| `uim_send_apdu` | `--uim-apdu-send` | required |
| `uim_read_transparent` | `--uim-read-transparent` | required |
| `loc_start` | `--loc-start` | - |
| `loc_stop` | `--loc-stop` | - |
| `sar_get_state` | `--sar-rf-get-state` | - |
| `sar_set_state` | `--sar-rf-set-state` | required |
| `tmd_get_devices` | `--tmd-get-devices` | - |
| `tmd_get_level` | `--tmd-get-level` | required |

| service | argument | uqmi option | type |
|---|---|---|---|
| wds | `apn` | `--apn` | string |
| wds | `auth_type` | `--auth-type` | string |
| wds | `username` | `--username` | string |
| wds | `password` | `--password` | string |
| wds | `ip_family` | `--ip-family` | string |
| wds | `autoconnect` | `--autoconnect` | bool |
| wds | `profile` | `--profile` | string |
| wds | `pdp_type` | `--pdp-type` | string |
| wds | `no_roaming` | `--no-roaming` | string |
| wds | `endpoint_type` | `--endpoint-type` | string |
| wds | `endpoint_iface` | `--endpoint-iface` | string |
| dms | `pin` | `--pin` | string |
| dms | `puk` | `--puk` | string |
| dms | `new_pin` | `--new-pin` | string |
| nas | `set_network_modes` | `--set-network-modes` | string |
| nas | `mcc` | `--mcc` | string |
| nas | `mnc` | `--mnc` | string |
| nas | `set_network_preference` | `--set-network-preference` | string |
| nas | `set_network_roaming` | `--set-network-roaming` | string |
| nas | `band_preference` | `--band-preference` | string |
| nas | `lte_bands` | `--lte-bands` | string |
| nas | `nr5g_sa_bands` | `--nr5g-sa-bands` | string |
| nas | `nr5g_nsa_bands` | `--nr5g-nsa-bands` | string |
| wms | `storage` | `--storage` | string |
| wms | `send_message_smsc` | `--send-message-smsc` | string |
| wms | `send_message_target` | `--send-message-target` | string |
| wms | `send_message_flash` | `--send-message-flash` | bool |
| wda | `dl_aggregation_protocol` | `--dl-aggregation-protocol` | string |
| wda | `dl_datagram_max_count` | `--dl-datagram-max-count` | string |
| wda | `dl_datagram_max_size` | `--dl-datagram-max-size` | string |
| wda | `ul_aggregation_protocol` | `--ul-aggregation-protocol` | string |
| wda | `ul_datagram_max_count` | `--ul-datagram-max-count` | string |
| wda | `ul_datagram_max_size` | `--ul-datagram-max-size` | string |
| wda | `flow_control` | `--flow-control` | string |
| uim | `uim_slot` | `--uim-slot` | string |
| uim | `uim_channel_id` | `--uim-channel-id` | string |
| uim | `uim_file_path` | `--uim-file-path` | string |
| loc | `interval_ms` | `--interval-ms` | string |

Not exported (refused): `--sync`, `--set-client-id`, `--get-client-id`, `--start-network`, `--stop-network`, `--set-autoconnect`.
<!-- END uqmi-commands -->

Each method accepts the arguments of its own service only. `wds_*`
parameter arguments are passed on although only `--start-network` used most
of them; that keeps the uqmi semantics for `--create-profile` and
`--modify-profile`.

### Refused uqmi commands

uqmid owns the data session and the client ids, so these uqmi commands are not
exported and the `uqmi` client refuses them:

| uqmi option | error text |
|---|---|
| `--start-network`, `--stop-network`, `--set-autoconnect` | `Refused by uqmid: data sessions are managed by uqmid, use ifup/ifdown or 'ubus call uqmid.modem.<name> up|down'` |
| `--get-client-id`, `--set-client-id` | `Refused by uqmid: client ids are managed by uqmid` |
| `--sync` | `Refused by uqmid: --sync would release the client ids of uqmid` |
| `--keep-client-id`, `--release-client-id` | accepted and ignored (uqmid keeps its clients) |

This is the only allowed difference from upstream uqmi output.

### `uqmi`

Runs a whole uqmi command line the way upstream uqmi does: parameter options
first, in the order given, then the commands, in the order given, stopping at
the first error. The `uqmi` client uses this so that every combination of
options behaves as before.

Arguments: `args` (array of strings: long option names with leading `--` and
their values, as uqmi's getopt would see them after `-d`, `-s`, `-t` are
removed), `timeout_ms` (the whole run; default 5000 per request, 30000 for a
network scan).

```
ubus call uqmid.modem.wwan uqmi '{"args": ["--get-pin-status", "--get-iccid"]}'
{
	"ok": true,
	"output": [
		{ "value": { "pin1_status": "verified", "pin1_verify_tries": 3,
			     "pin1_unblock_tries": 10, "pin2_status": "not_verified",
			     "pin2_verify_tries": 3, "pin2_unblock_tries": 10 } },
		{ "value": "8988211000000000001" }
	]
}
```

`output` holds one entry for each step that uqmi would print, in order.
`value` is the JSON value uqmi prints; when the printed value is a named
member (uqmi prints `"name": value`), the entry also has `"name"`. The
client rebuilds the blob and formats it with the same libubox call, so the
text is identical byte for byte, in single line and indented mode.

`ok` false means uqmi would exit with -1: the last entry holds the error
text. When the run stopped on a timeout the reply also has
`"timed_out": true`; the last entry is then `"Unknown error"`, which is what
upstream uqmi prints for a cancelled request, and the client prints
`Request timed out` on stderr as uqmi does.

A refused option gives `ok` false with the refusal as the only entry,
before anything is sent to the modem.

An option that uqmi's getopt refuses gives `ok` false, an empty `output`
and the getopt message in `usage`, also before anything is sent:

```
ubus call uqmid.modem.wwan uqmi '{"args": ["--foo"]}'
{ "output": [ ], "ok": false, "usage": "unrecognized option '--foo'" }
```

The texts are `unrecognized option '<arg>'` and
`option '<arg>' requires an argument`. The client prints
`uqmi: <usage>` and its usage text on stderr and exits 1, as uqmi did.

What the uqmi command code writes on stderr (for example
`Invalid service name 'foo'`) is in `"stderr"`, verbatim with its line
ends; the client writes it to stderr. The field is left out when empty.

### `request`

Sends one raw QMI message and returns the answer as it came. Meant for
messages no other method covers; the modem's state is the caller's
responsibility.

Arguments:

| argument | type | meaning |
|---|---|---|
| `service` | int, 0 to 255 | QMI service number (0 is CTL) |
| `message` | int, 0 to 65535 | message id |
| `tlvs` | array of `{"type": int 0 to 255, "value": "<hex>"}`, optional | the request TLVs, sent in this order; `value` is an even number of hex digits (upper or lower case), `""` for an empty TLV |
| `timeout_ms` | int, optional | as in "Conventions": default 5000, at most 120000 |

Integers are 32 bit (a JSON number that needs more is refused). Any other argument, a value of the
wrong type or out of range, a TLV without `type` or `value`, or a TLV
table with other members is refused with `INVALID_ARGUMENT` and
`"Invalid argument"`, and nothing is sent. The whole message (marker,
QMUX and QMI headers and the TLVs) must fit in 4096 bytes, as a
per-command method's request does; a larger one is refused the same way.

```
ubus call uqmid.modem.wwan request '{"service": 2, "message": 37, "tlvs": []}'
{
	"result": 0,
	"error": 0,
	"tlvs": [
		{ "type": 2, "value": "00000000" },
		{ "type": 17, "value": "343930313534323033323337353138" }
	]
}
```

The reply has every TLV of the answer, the result TLV (type 2) included,
in the order the modem sent them, values in lower case hex. `result` and
`error` are the two numbers of the result TLV; they are left out when the
answer has no well-formed result TLV. A QMI error in the result TLV is not
a ubus error: the call succeeds and the reply has the numbers, e.g.
`"result": 1, "error": 94` for "Not supported".

The message goes out on uqmid's own client of the service (the one the
per-command methods use; CTL has no clients), never on the WDS clients of
the data session. Like a per-command method it is one run (see "Runs"):
it waits in the same queue, so it never goes out in the middle of a uqmi
run, it counts towards the 32 waiting runs, and `timeout_ms` counts from
the start of the run.

ubus errors are used when no answer can be given:

| ubus status | `error` | when |
|---|---|---|
| `INVALID_ARGUMENT` (2) | `"Invalid argument"` | see above |
| `NOT_SUPPORTED` (8) | `"Refused by uqmid: ..."` | a refused message (below) |
| `NOT_SUPPORTED` (8) | `"Service not supported by the modem"` | the modem did not list the service in its version info |
| `UNKNOWN_ERROR` (9) | `"Failed to connect to service"` | no client id for the service |
| `UNKNOWN_ERROR` (9) | `"Too many requests"` | 32 runs already wait |
| `TIMEOUT` (7) | `"Request timed out"` | no answer within `timeout_ms`, or the modem does not answer (resync, unresponsive) |
| `CONNECTION_FAILED` (10) | `"Modem not available"` | the modem is `gone`, or went away during the call |

Refused with `NOT_SUPPORTED`, before anything is sent:

| service | messages | error text |
|---|---|---|
| CTL (0) | every message except "get version info" (0x0021) | `Refused by uqmid: client ids are managed by uqmid` |
| WDS (1) | "start network" (0x0020), "stop network" (0x0021), "set autoconnect settings" (0x0051) | `Refused by uqmid: data sessions are managed by uqmid, use ifup/ifdown or 'ubus call uqmid.modem.<name> up|down'` |
| every service but CTL | "reset" (0x0000) | `Refused by uqmid: the message would change the state of uqmid's client` |
| WDS (1) | "set IP family" (0x004d), "bind mux data port" (0x00a2), "set event report" (0x0001), "indication register" (0x0003) | same |
| DMS (2) | "set event report" (0x0001) | same |
| NAS (3) | "set event report" (0x0002), "register indications" (0x0003) | same |
| WMS (5) | "set event report" (0x0001) | same |
| UIM (11) | "register events" (0x002e) | same |

The last group would change what uqmid's client of the service is set to
or which indications it gets, which uqmid's state machines and the other
methods rely on. uqmi sent such messages on a client of its own (see
"Client state"); a raw request cannot, because each call is one message.

### `subscribe_indications`, `unsubscribe_indications`

Arguments: `event` (one of the event names in "Events"), and for `signal`
optionally `thresholds` (RSSI in dBm, -128 to 127), `rsrp_thresholds` (LTE
RSRP in dBm, -140 to -44) and `snr_thresholds` (LTE SNR in dB, -20 to 30),
each an array of at most 16 integers.
Turns the matching indications on in the modem, so the event is sent, and
off again when the last subscriber leaves.

```
ubus call uqmid.modem.wwan subscribe_indications '{"event": "signal", "thresholds": [-100, -85, -70]}'
ubus call uqmid.modem.wwan unsubscribe_indications '{"event": "signal", "thresholds": [-100, -85, -70]}'
```

Reply: none. The call returns before the modem answers; a modem that
refuses the indications sends no event, and uqmid logs it.

- Subscriptions are counted per call, per modem; they are not tied to the
  ubus client that made them. `unsubscribe_indications` undoes one: the
  latest subscription of that event with the same thresholds (in any
  order), or, without `thresholds`, the latest of that event.
- `signal`: the modem reports at its own discretion when no subscription
  gives thresholds; otherwise uqmid configures, per kind, the union of the
  thresholds of all `signal` subscriptions ("config signal info": RSSI in
  TLV 0x10, RSRP in TLV 0x16, SNR in 0.1 dB in TLV 0x13), and the modem
  reports each crossing of any of them. A subscription that would bring a
  union beyond 16 values is refused. Some modems report nothing without
  thresholds (the Dell DW5821E does); RSRP and SNR thresholds follow LTE
  changes that leave the RSSI where it was.
  `unsubscribe_indications` with thresholds matches a subscription with
  the same lists of every kind.
- `sms_new`: WMS "set event report" with the new message indicator.
- `state`, `sim`, `serving_system`, `packet_service` are always sent:
  subscribing to them succeeds and changes nothing, and unsubscribing
  never stops them.
- `nmea` follows `loc_start` and `loc_stop` (service note `loc`):
  subscribing succeeds and changes nothing, unsubscribing never stops it.
  A subscription does not start GNSS, which would power the receiver
  behind the caller's back.
- Subscriptions outlive a resync and the modem going `gone`: the
  indications are asked for again when the modem registers again (the
  NAS indications are set when the modem starts its network search). A
  subscription made while the modem is not reachable takes effect then.

| status | when | `error` |
|---|---|---|
| `INVALID_ARGUMENT` (2) | `event` missing or unknown | `"Unknown event"` |
| `INVALID_ARGUMENT` (2) | `thresholds` for another event than `signal`, a value out of range, more than 16, or a union beyond 16 | `"Invalid argument"` |
| `INVALID_ARGUMENT` (2) | `unsubscribe_indications` without a matching subscription | `"Not subscribed"` |

### Methods beyond uqmi

Added in phase 4 for OneManager (plan section 5). Same conventions as the
per-command methods. Field names follow libqmi's names in snake case.

| method | arguments | reply |
|---|---|---|
| `dms_get_ids` | - | `{"esn", "imei", "meid", "imeisv"}`, strings, in this order, each left out when the modem sends no such TLV, `{}` when it sends none (QMI DMS "Get IDs" 0x0025: TLVs 0x10, 0x11, 0x12, 0x13) |
| `dms_get_model`, `dms_get_revision`, `dms_get_manufacturer` | - | `{"value": "<text>"}`, no data when the TLV is missing (DMS 0x0022 "Get Model", 0x0023 "Get Revision", 0x0021 "Get Manufacturer": TLV 0x01) |
| `nas_get_home_network` | - | `{"mcc", "mnc", "includes_pcs_digit", "description"}` (see "Service `nas`") |
| `nas_get_network_time` | - | `{"3gpp": {"date", "time", "day_of_week", "timezone_offset", "daylight_saving", "radio_interface"}, "3gpp2": {..}}` (see "Service `nas`") |
| `nas_get_operator_name` | - | `{"spn", "plmn_name", "long_name", "short_name"}` (see "Service `nas`") |
| `nas_get_rf_band_info` | - | `{"bands": [{"radio_interface", "band_class", "band", "channel", "bandwidth"}]}` (see "Service `nas`") |
| `nas_get_system_selection` | - | `{"mode_preference": [..], "band_preference": "<hex>", "lte_band_preference": [<band numbers>], "nr5g_sa_band_preference": [<band numbers>], "nr5g_nsa_band_preference": [<band numbers>], "roaming_preference", "network_selection"}` (see "Service `nas`") |
| `nas_set_system_selection` | adds `band_preference` (hex string), `lte_bands` (band numbers, comma separated; the extended LTE band TLV when a band is above 64), `nr5g_sa_bands` and `nr5g_nsa_bands` (NR band numbers, comma separated, 1 to 512) | none |
| `uim_read_transparent` | `value` (file id, hex), `uim_file_path` (hex), `uim_slot` (optional) | `{"data": "<hex>", "sw1", "sw2"}`, see service `uim` |
| `sar_get_state` | - | `{"state": <int>}` (0 default, 1 to 8) |
| `sar_set_state` | `value` (the state, `"0"` to `"8"`) | none |
| `loc_start` | `interval_ms` (string, milliseconds between NMEA reports, 100 to 3600000, default `1000`) | none; NMEA arrives as the `nmea` event (see service note `loc`) |
| `loc_stop` | - | none |
| `tmd_get_devices` | - | `{"devices": ["<id>", ...], "max_level": {"<id>": <int>, ...}}` |
| `tmd_get_level` | `value`: the device id (string, 1 to 32 bytes) | `{"level": <int>, "mitigation": <int>}` (missing ones left out) |

Exact field lists are fixed in this file before each method is coded.

## Events

Sent with `ubus send` as `uqmid.modem.<name>.<event>`. Every event has
`"name"`.

| event | when | fields |
|---|---|---|
| `state` | modem state changes, including `gone` and `unresponsive` | `state`, `previous`, `reason` |
| `sim` | SIM state changes | `name`, `state` (`ready`, `pin_required`, `puk_required`, `absent`, `error`), `pin_retries`, `puk_retries`; sent when `state` changes |
| `serving_system` | NAS serving system indication | same fields as `nas_get_serving_system`: `registration`, `radio_interface`, `plmn_mcc`, `plmn_mnc`, `plmn_description`, `roaming` (each only when the modem sent it) |
| `packet_service` | WDS packet service status indication | `name`, `connected` (bool), `family` (`ipv4`/`ipv6`), `reason` (QMI call end reason number, 0 when connected), `verbose_type` and `verbose_reason` (the modem's detailed cause: QmiWdsVerboseCallEndReasonType, e.g. 3 call manager or 6 3GPP, and its reason; only on a disconnect that carries one) |
| `address` | a family is up while the other one of `ipv4v6` is still starting (`status` waits for both) | `name`, `family` (`ipv4`/`ipv6`), `address`, `session` (the number the session gets) |
| `session` | a session is ready (its addresses read) or the modem changed its settings (see `status`) | `name`, `session` (the new number), `reason` (`started` or `changed`) |
| `signal` | NAS signal info indication (subscription) | same fields as `nas_get_signal_info`: `type` and its values; with LTE and 5G NR at once (EN-DC), `value`: the array of both, as `nas_get_signal_info` replies |
| `sms_new` | WMS event report with a new message (subscription) | `storage` (`sim` or `me`, the names of uqmi's `--storage`), `index` (int, for `wms_get_message`) |
| `nmea` | LOC NMEA indication, while LOC is started with `loc_start` (see service note `loc`) | `sentence` |

`state`, `sim`, `serving_system`, `packet_service`, `address` and `session` are always sent,
`nmea` while LOC is started. `signal` and `sms_new` only while somebody is
subscribed (see `subscribe_indications`).

`serving_system` is sent for every serving system indication of the modem,
from the start of the network search on; it does not wait for a change. The
modem state machine uses the same indication: while the modem searches a
network, an indication that says registered moves it on at once instead of
at the next 5 s poll (the poll stays, for modems that send no
indications). The other NAS indications uqmid used to ask for (system
info, subscription info) are turned off: nothing used them.

`signal` and `sms_new` carry what the indication carries; an indication
without the fields (a WMS event report for a message routed to the host, a
signal indication without any signal) sends no event.

```
ubus listen uqmid.modem.wwan.state
{ "uqmid.modem.wwan.state": { "name": "wwan", "state": "gone", "previous": "live", "reason": "Device removed" } }
```

## The `uqmi` client

`uqmi` keeps its command line and its output. It is a small ubus client
(`uqmi/uqmi.c`, `uqmi/client.c`) and never opens the device: the device
code, the MBIM code and the command handlers are not in it.

- Options are parsed as uqmi parsed them, with the same getopt table (built
  from `uqmi/commands*.h`, so a new command in the table is a new client
  option too). A getopt error prints getopt's message and the usage text on
  stderr and exits 1, before anything else; so does a missing `-d`
  (`No device given`). `--keep-client-id` and `--release-client-id` with an
  unknown service print `Invalid service <name>` and exit 1, as before;
  otherwise they are passed on and ignored by uqmid.
- `-d <device>` names the modem: the client calls `uqmid list` and uses the
  modem whose `device` is the same file (compared by name, then through
  symlinks with `realpath()`, which opens nothing); if none, the modem whose
  `name` is the argument. No match: `Failed to open device` on stderr,
  exit code 2, as before.
- `-s` prints single lines, as before.
- `-t <ms>` is passed as `timeout_ms`, the time for the whole run as in
  uqmi; values below 1 are sent as 1, above 120000 as 120000.
- `-m` (MBIM) is ignored: the driver was chosen at `add_modem`.
- Every other option goes to the `uqmi` method, as `--<long name>` and its
  value, in the order given. Each entry of `output` is printed with
  `blobmsg_format_json_indent()` as uqmi printed its result, so the text is
  the same byte for byte. `stderr` is written to stderr first, then
  `Request timed out` when the reply has `timed_out`, then the output.
  Exit code 0 if `ok`, else -1 (255).
- With `usage` in the reply (uqmid refused an option that the client took:
  the two command tables differ) it prints `uqmi: <usage>` and the usage
  text on stderr and exits 1.
- uqmid not running, no ubusd, or no answer to `list` in time:
  `Failed to connect to uqmid` on stderr, exit code 2.
- The call itself fails: `NOT_FOUND` (the modem was removed) or
  `CONNECTION_FAILED` with an `error` (its device is gone) give
  `Failed to open device`, exit 2; `TIMEOUT` gives `Request timed out`,
  exit -1; any other status prints the reply's `error` (or the ubus status
  text), exit -1.
- The client waits at most `timeout_ms` plus 2 seconds for ubus, `list`
  included. Without `-t` it waits 10 seconds per command that sends a
  request (30 seconds for `--network-scan`) plus 2 seconds. A run that
  waits behind others in uqmid's queue can take longer than that; the
  client then gives up with `Request timed out` and the run still happens.
- The ubus socket is the default one; the environment variable
  `UQMI_UBUS_SOCKET` names another (the tests use it).

## Service notes

What applies to the methods of one QMI service only: extra replies,
fixtures that matter, quirks of uqmi kept on purpose, bugs fixed. Each
service has its own subsection so that work on different services never
touches the same lines (see docs/phase2-parallel.md).

### Service `ctl`

`ctl_version` and `ctl_set_data_format` go to the CTL client (client id 0).
`ctl_set_data_format` sets the data format of the QMI link; it does not
change the WDA data format. `--sync`, `--get-client-id` and
`--set-client-id` are refused (see "Refused uqmi commands").

### Service `dms`

Every uqmi DMS command is a method: `dms_get_capabilities`,
`dms_get_pin_status`, `dms_verify_pin1`, `dms_verify_pin2`,
`dms_set_pin1_protection`, `dms_set_pin2_protection`, `dms_change_pin1`,
`dms_change_pin2`, `dms_unblock_pin1`, `dms_unblock_pin2`,
`dms_get_iccid`, `dms_get_imsi`, `dms_get_imei`, `dms_get_msisdn`,
`dms_get_operating_mode`, `dms_set_operating_mode`, `dms_reset`,
`dms_set_fcc_authentication`. The PIN commands take `pin`, `new_pin` and
`puk` (uqmi's `--pin`, `--new-pin`, `--puk`) as arguments:

```
ubus call uqmid.modem.wwan dms_get_pin_status
{
	"pin1_status": "not_verified",
	"pin1_verify_tries": 3,
	"pin1_unblock_tries": 10,
	"pin2_status": "not_verified",
	"pin2_verify_tries": 3,
	"pin2_unblock_tries": 10
}
ubus call uqmid.modem.wwan dms_change_pin1 '{"pin": "1234", "new_pin": "2468"}'
ubus call uqmid.modem.wwan dms_unblock_pin1 '{"puk": "12345678", "new_pin": "1234"}'
ubus call uqmid.modem.wwan dms_set_pin1_protection '{"pin": "1234", "value": "disabled"}'
ubus call uqmid.modem.wwan dms_get_imei
{
	"value": "490154203237518"
}
ubus call uqmid.modem.wwan dms_get_capabilities
{
	"max_tx_channel_rate": 50000000,
	"max_rx_channel_rate": 150000000,
	"data_service": "simultaneous_cs_ps",
	"sim": "supported",
	"networks": [ "gsm", "umts", "lte", "5gnr" ]
}
ubus call uqmid.modem.wwan dms_set_operating_mode '{"value": "online"}'
```

As in uqmi, the commands that need `pin`, `new_pin` or `puk` answer
`INVALID_ARGUMENT`, `{"error": "Missing argument"}` without them, and
`set_pin*_protection` takes `enabled` or `disabled` in any case. A getter
whose answer lacks its TLV replies with no data. PIN failures come back as
the modem's error (`"Incorrect PIN"`, `"PIN blocked"`, `"PIN always
blocked"`); `dms_get_pin_status` gives the tries left.

The DMS client is shared with uqmid's own state machine:
`dms_set_operating_mode` changes the mode the state machine reads, and
the state machine sets the mode again when `up`/`down` or a recovery asks
for it. `dms_reset` resets the QMI client it is sent on (indication
registrations and the like), so it belongs in the `own_client` list
(`uqmid/cmd_table.c`) and runs on a client of its own, as in uqmi, never
on the client of the state machine.

Added in phase 4, as uqmi commands of uqmid's tree (upstream uqmi has
none of them, so there is no golden compare; the `uqmi` client gets the
options): `dms_get_ids` (`--get-ids`), `dms_get_model` (`--get-model`),
`dms_get_revision` (`--get-revision`), `dms_get_manufacturer`
(`--get-manufacturer`). They run on the shared DMS client and change
nothing in the modem. A modem error comes back as for the other getters
(`{"error": "<QMI error text>"}`, ubus status by the error):

```
ubus call uqmid.modem.wwan dms_get_ids
{
	"imei": "490154203237518",
	"meid": "35000000000001",
	"imeisv": "01"
}
ubus call uqmid.modem.wwan dms_get_model
{
	"value": "EM7455"
}
uqmi -s -d /dev/cdc-wdm0 --get-revision
"SWI9X30C_02.33.03.00"
```

Fixed (no golden compare, upstream uqmi crashes or sends a broken message):

- `dms_get_capabilities` with a radio interface number that uqmi's table
  has no name for (0, 3, 6, 7, 9 = TDS): upstream uqmi passes a NULL
  string and crashes. uqmid prints `"unknown"`, as uqmi does for numbers
  past the end of its table.
- A `value`, `pin`, `new_pin` or `puk` longer than 255 bytes: a QMI string
  has a one-byte length, so upstream uqmi sends a wrong length (and aborts
  when the message buffer overflows). uqmid answers `INVALID_ARGUMENT`,
  `{"error": "Invalid argument"}` (uqmi's own text) and sends nothing.

### Service `loc`

LOC (0x10) is the modem's GNSS receiver. uqmid has two methods for it,
`loc_start` and `loc_stop`, which are also uqmi commands (`--loc-start`,
`--loc-stop`; upstream uqmi had no LOC commands). Their messages come from
libqmi's `qmi-service-loc.json` (see `data/README`); only the messages
these methods use are imported.

`loc_start` takes `interval_ms` (uqmi: `--interval-ms <ms>`), the time
between two position reports, as a decimal string from 100 to 3600000,
`1000` when left out. Anything else is refused before anything is sent:
`INVALID_ARGUMENT`, `{"error": "Invalid interval (100-3600000 ms)"}`. It
sends two requests:

1. "Register Events" (0x0021): the event mask (TLV 0x01) with only the
   NMEA bit (0x4) set;
2. "Start" (0x0022): session id 1 (TLV 0x01), periodic fixes (TLV 0x10,
   1), the minimum interval between position reports (TLV 0x13,
   `interval_ms`).

`loc_stop` sends "Register Events" with an empty mask, then "Stop"
(0x0023) for session id 1. So the `nmea` events end even if the modem
refuses the stop. Both reply with no data. A QMI error is a ubus error as
for every per-command method, e.g. `{"error": "Not supported"}` from a
modem without LOC.

```
ubus call uqmid.modem.wwan loc_start '{"interval_ms": "1000"}'
ubus listen uqmid.modem.wwan.nmea
{ "uqmid.modem.wwan.nmea": { "name": "wwan", "sentence": "$GPGGA,,,,,,0,,,,,,,,*66" } }
ubus call uqmid.modem.wwan loc_stop
```

Which client: both commands run on uqmid's main LOC client, never on a
client of the run (they are not in the list under Conventions, "Client
state"). The modem sends NMEA indications to the client that registered
for them, and a client of the run is released when the run ends, which
would end the indications with it. uqmid's main LOC client stays, so the
indications keep coming after `loc_start` has replied. There is one LOC
session per modem: `loc_start` again changes the interval, and `loc_stop`
from any caller stops it.

The `nmea` event: uqmid listens for the NMEA indication (0x0026) on its
main LOC client. Its NMEA string (TLV 0x01) may hold several sentences;
each sentence becomes one event, in order, with `sentence` without its
line end. Empty lines are skipped. The events follow what the modem sends:
after `loc_stop` the modem no longer sends NMEA to uqmid's client.
`subscribe_indications` takes `nmea` and changes nothing: the events
follow `loc_start` and `loc_stop`, not subscriptions.

When the modem goes away, stops answering or is synced again, its client
ids are gone and with them the LOC session: no more `nmea` events. uqmid
does not start LOC again by itself; call `loc_start` once the modem is
back (the `state` event says when).

Tested against the fake device only (`tests/fake/loc.py`); the case for a
real modem is in `docs/hardware-test.md` under phase 4, `phase4-loc`.

### Service `nas`

The `nas` methods print what uqmi prints for the same option. Options that
only feed a later command (`set_network_modes`, `set_network_preference`,
`set_network_roaming`, `mcc`, `mnc`) are arguments of the method that sends
them; they never change what another run sends.

`nas_set_system_selection` and `nas_set_plmn` send one "set system
selection preference" request with every selection given in the same call,
as uqmi does for options on one command line. Both print nothing.

```
ubus call uqmid.modem.wwan nas_set_system_selection '{"set_network_modes": "lte,umts", "set_network_roaming": "off"}'
ubus call uqmid.modem.wwan nas_set_plmn '{"mcc": "0", "mnc": "0"}'
ubus call uqmid.modem.wwan nas_get_plmn
{
	"mode": "automatic"
}
```

`nas_network_scan` waits up to 30 seconds for the modem (other requests
5 seconds); a `timeout_ms` argument still bounds the whole run. A scan that
takes longer answers `TIMEOUT`, `{"error": "Request timed out"}`.

`nas_get_tx_rx_info` takes the radio in `value` (`gsm`, `umts`, `lte`,
`5gnr`); anything else answers `INVALID_ARGUMENT`,
`{"error": "Invalid argument"}`, as uqmi does.

`nas_get_cell_location_info` keeps uqmi's output, which is not strict JSON:
the cells inside `intrafrequency_lte_info` and the other lists are tables
without a name, and some names repeat. ubus passes it as uqmi prints it.

Fixed: `plmn_description` of `nas_get_serving_system` (and of the
`serving_system` event) is left out when it is not UTF-8. The TLV names no
coding, and a network that sends its name in UCS-2 or GSM 7-bit made uqmi
print raw bytes, which is not valid JSON. UTF-8 names print as in uqmi.

Fixed: upstream uqmi indexes its name tables with the modem's value
without a bounds check, and reads past the table or a NULL entry (a crash
or garbage) when the modem sends a value it does not know. uqmid prints
`"unknown"` for such a value, as uqmi already does for the registration
state and the radio interface. This covers `service_status`,
`true_service_status`, `domain`, `service`, `roaming_status` and
`cell_access_status` of `nas_get_system_info`, `bandwidth` and `state` of
`nas_get_lte_cphy_ca_info`, and `mode` of `nas_get_plmn`. Known values print
as in uqmi.

### Service `sar`

SAR (0x11), the RF SAR state the modem applies to its transmit power. Two
uqmi commands that upstream uqmi does not have, from libqmi's "RF Set
State" (0x0001, request TLV 0x01: the state, 32 bit) and "RF Get State"
(0x0002, answer TLV 0x10: the state, 32 bit):

| uqmi option | method | `value` | prints |
|---|---|---|---|
| `--sar-rf-get-state` | `sar_get_state` | - | `"state": <int>` |
| `--sar-rf-set-state <state>` | `sar_set_state` | `0` to `8` | nothing |

The option names are qmicli's. The state is libqmi's `QmiSarRfState`: 0
is the default state, 1 to 8 the states the modem's firmware defines for
the board; what each one does is up to the firmware.

```
ubus call uqmid.modem.wwan sar_set_state '{"value": "2"}'
(no reply)

ubus call uqmid.modem.wwan sar_get_state
{ "state": 2 }
```

The method takes `value` as a string, as every per-command method does, so
the same command line works with `uqmi`. A state that is not a number from
0 to 8 answers `INVALID_ARGUMENT`, `{"error": "Invalid SAR RF state (0-8)"}`,
and nothing is sent. An answer without the state TLV prints nothing, so
`sar_get_state` then replies with no data. A modem without SAR answers
`UNKNOWN_ERROR`, `{"error": "Not supported"}`.

The SAR methods run on uqmid's main SAR client, allocated at the first
call. Neither command changes the state of its client.

#### Methods beyond uqmi (phase 4)

Each is a uqmi command too (`--get-home-network`, `--get-network-time`, `--get-operator-name`,
`--get-rf-band-info`, `--get-system-selection`, and the options
`--band-preference <hex>`, `--lte-bands <list>`, `--nr5g-sa-bands <list>`
and `--nr5g-nsa-bands <list>`), so the `uqmi` method and
the `uqmi` client have them. A member is left out when the modem leaves its
TLV out; an answer without any of them is `{}` (or `{"bands": []}`).

`nas_get_home_network` ("get home network", 0x25):

```
ubus call uqmid.modem.wwan nas_get_home_network
{ "mcc": 1, "mnc": 1, "includes_pcs_digit": false, "description": "Example" }
```

`mcc` and `mnc` are numbers, as `nas_get_serving_system` prints them;
`includes_pcs_digit` (from TLV 0x12) says whether the MNC has three digits
(`1` then is `001`). `description` is the modem's text as it sends it.

`nas_get_network_time` ("get network time", 0x7D, libqmi 1.36): the time
that the network last sent (NITZ), as `qmicli --nas-get-network-time`.

```
ubus call uqmid.modem.wwan nas_get_network_time
{ "3gpp": { "date": "2026-12-12", "time": "05:28:18", "day_of_week": "saturday",
            "timezone_offset": 420, "daylight_saving": 0, "radio_interface": "lte" } }
```

`3gpp` is TLV 0x11, `3gpp2` TLV 0x10, each only when the modem sends it
(`{}` before the network sent a time). `date` and `time` are UTC;
`day_of_week` is `monday` to `sunday` (`unknown` for another number);
`timezone_offset` is in minutes from UTC (the modem sends quarter hours);
`daylight_saving` is the adjustment in hours (0, 1 or 2) that the network
included; `radio_interface` uses the names of `nas_get_serving_system`.

`nas_get_operator_name` ("get operator name", 0x39):

- `spn`: the service provider name of the SIM (TLV 0x10), up to the first
  0xff padding byte;
- `plmn_name`: the operator string name (TLV 0x13);
- `long_name`, `short_name`: the network name from NITZ (TLV 0x14) or, when
  the modem sends no NITZ name, from the first PLMN name record (TLV 0x12),
  decoded to UTF-8 from the GSM 7 bit default alphabet (packed, spare bits
  honoured) or from UCS-2 (little endian, as libqmi reads it). A name in
  another coding is left out; an empty name is `""`.

```
ubus call uqmid.modem.wwan nas_get_operator_name
{ "spn": "Example", "plmn_name": "EXAMPLE", "long_name": "Example Mobile", "short_name": "ExMo" }
```

`nas_get_rf_band_info` ("get RF band information", 0x31): one entry per
radio interface the modem reports, from the extended list (TLV 0x11, 32 bit
channels) when the modem sends it, else from TLV 0x01.

- `radio_interface`: as in `nas_get_system_info` (`gsm`, `umts`, `lte`,
  `5gnr`, ..., `unknown`);
- `band_class`: the QMI active band number as the modem sends it (libqmi's
  `QmiNasActiveBand`, e.g. 122 for E-UTRA band 3);
- `band`: the 3GPP band number for an E-UTRA or NR band class (3, 78);
  left out for other band classes;
- `channel`: EARFCN, UARFCN, ARFCN or NR-ARFCN;
- `bandwidth`: MHz as a string (`"1.4"`, `"20"`, `"100"`) from the bandwidth
  list (TLV 0x12) entry of the same radio interface, as libqmi's
  `QmiNasDLBandwidth` defines the values; `"unknown"` for other values; left
  out when the modem sends no bandwidth for that interface.

```
ubus call uqmid.modem.wwan nas_get_rf_band_info
{ "bands": [ { "radio_interface": "lte", "band_class": 122, "band": 3, "channel": 1300, "bandwidth": "20" } ] }
```

`nas_get_system_selection` ("get system selection preference", 0x34, the
message `nas_get_plmn` reads too):

- `mode_preference`: the modes of TLV 0x11, with the names that
  `set_network_modes` takes, in its order: `cdma` (1x or 1xEV-DO),
  `td-scdma`, `gsm`, `umts`, `lte`, `5gnr`;
- `band_preference`: TLV 0x12, the 64 bit band mask in hex, without `0x`
  and leading zeros (`"0"` when empty), as `band_preference` takes it;
- `lte_band_preference`: band numbers (bit n is band n + 1) from the
  extended LTE band TLV (0x23, 256 bands) when the modem sends it, else from
  TLV 0x15 (64 bands);
- `nr5g_sa_band_preference`, `nr5g_nsa_band_preference`: NR band numbers
  (bit n is band n + 1, `78` is n78) from the NR5G SA band TLV (0x2c) and
  the NR5G NSA band TLV (0x2d), 512 bands each; each is left out when the
  modem sends no such TLV (a modem without 5G NR, or firmware older than
  these TLVs);
- `roaming_preference`: `off`, `only`, `not_flashing`, `any` (`any`, `only`
  and `off` are the names `set_network_roaming` takes), else `unknown`;
- `network_selection`: `automatic` or `manual` (else `unknown`), as `mode`
  of `nas_get_plmn`.

```
ubus call uqmid.modem.wwan nas_get_system_selection
{ "mode_preference": [ "gsm", "umts", "lte" ], "band_preference": "2000000400e80380", "lte_band_preference": [ 1, 3, 7, 20 ], "roaming_preference": "any", "network_selection": "automatic" }
```

`nas_set_system_selection` (and `nas_set_plmn`, which sends the same
message) take two more arguments, sent in the same request as the others:

- `band_preference`: hex, with or without `0x`, up to 64 bits, in TLV 0x12.
  Anything else answers `INVALID_ARGUMENT`,
  `{"error": "Invalid band preference"}`;
- `lte_bands`: E-UTRA band numbers, comma separated (`"1,3,7,20"`), 1 to
  256. All of them 64 or below: TLV 0x15, which every modem knows; any band
  above 64: the extended LTE band TLV 0x24 (256 bits) alone, which older
  modems refuse. Empty, a band out of range or not a number answers
  `INVALID_ARGUMENT`, `{"error": "Invalid LTE band"}`;
- `nr5g_sa_bands`, `nr5g_nsa_bands`: NR band numbers without the `n`,
  comma separated (`"1,28,41,78"`), 1 to 512, in the NR5G SA band TLV
  (0x2f) and the NR5G NSA band TLV (0x30). Each sets only its own mode: a
  band lock for both SA and NSA needs both arguments. A modem without
  these TLVs ignores or refuses them, as it does with other selection TLVs
  it does not know. Empty, a band out of range or not a number answers
  `INVALID_ARGUMENT`, `{"error": "Invalid NR5G band"}`.

Nothing is sent when an argument is refused. On one `uqmi` command line the
set request goes after the other commands of the line, as uqmi does for
`--set-network-modes`, so `--get-system-selection` on the same line shows
the values from before the set.

```
ubus call uqmid.modem.wwan nas_set_system_selection '{"lte_bands": "1,3,7,20", "set_network_modes": "lte"}'
(no reply)

ubus call uqmid.modem.wwan nas_set_system_selection '{"nr5g_sa_bands": "78", "nr5g_nsa_bands": "78"}'
(no reply)
```

### Service `uim`

Eight methods from uqmi and one beyond it, each one request. The eight
print what uqmi prints:

- `uim_get_sim_state`: "get card status". The first card that is present
  (`card_slot` is its index + 1) and its first application of a known
  type: `card_application_state`, `pin1_status`, `pin1_verify_tries`,
  `pin1_unlock_tries`, and `pin2_*` only when the card has such an
  application. When the application says that the UPIN replaces PIN1,
  the PIN1 fields come from the card's UPIN. An application state beyond
  `ready` is `unknown`; a PIN state uqmi has no name for is `Unknown`. No
  card present: `{}`.
- `uim_verify_pin1`, `uim_verify_pin2`: "verify PIN" with `value`, always
  on the card in slot 1 (uqmi does not use `uim_slot` here). uqmi does not
  check the PIN; it goes to the modem as given. No reply data.
- `uim_power_off`, `uim_power_on`: "power off/on SIM" for `uim_slot`. No
  reply data.
- `uim_open_logical_channel`: "open logical channel" for `uim_slot` with
  the AID in `value` (hex, at most 16 bytes); replies `channel_id`, `sw1`,
  `sw2` (0 when the modem leaves them out).
- `uim_close_logical_channel`: "logical channel" for `uim_slot` and
  `uim_channel_id`. No reply data.
- `uim_send_apdu`: "send APDU" for `uim_slot` with the command in `value`
  (hex, at most 1024 bytes); replies `{"response": "<hex>"}`.

```
ubus call uqmid.modem.wwan uim_get_sim_state
{
	"card_slot": 1,
	"card_application_state": "ready",
	"pin1_status": "verified",
	"pin1_verify_tries": 3,
	"pin1_unlock_tries": 10,
	"pin2_status": "verified",
	"pin2_verify_tries": 3,
	"pin2_unlock_tries": 10
}

ubus call uqmid.modem.wwan uim_send_apdu '{"uim_slot": "1", "uim_channel_id": "2", "value": "00b0000010"}'
{ "response": "0102030405069000" }
```

Argument errors (`INVALID_ARGUMENT`, uqmi's text, nothing sent):

| case | error |
|---|---|
| `uim_slot` not 1 or 2 | `Invalid UIM-Slot value. Allowed: [1,2]` |
| `uim_channel_id` not 1 to 4 | `Invalid Channel-ID value. Allowed: [1,2,3,4]` |
| no `uim_slot` (power, close, APDU) | `UIM-Slot not set. Use --uim-slot <slot> to set it.` |
| no `uim_slot` (open) | `UIM-Slot not set` |
| no `uim_channel_id` (close) | `Invalid channel-id set.` |
| AID odd length, over 16 bytes or not hex | `Invalid AID argument` |
| APDU odd length, over 1024 bytes or not hex | `Invalid APDU argument` |

`uim_read_transparent` (phase 4, `--uim-read-transparent <file id>`) reads
a whole transparent elementary file of the SIM: one "read transparent"
request with offset 0 and length 0 (the whole file).

- `value`: the file id, hex (`"6f07"`, `"0x6F07"`), at most `ffff`.
- `uim_file_path` (`--uim-file-path`): the path to the file from the MF, the
  file ids one after the other, 4 hex digits each, 1 to 8 of them:
  `"3f00"` for a file under the MF, `"3f007fff"` for one in the USIM
  application. Sent as QMI wants it, each id little endian.
- `uim_slot`: without it the file is read on the primary GSM/UMTS
  provisioning session (the application uqmid itself reads the IMSI from);
  with it, on the card session of that slot (`card slot 1` or `2`), for
  files outside any application.

The reply has `data` (the file, hex, `""` when the modem sends no data) and
`sw1` and `sw2` (the card's status words) when the modem sends them. A file
the card does not have is a QMI error (`"SIM file not found"`, or
`"Access denied"`, ...), with `UNKNOWN_ERROR` as for any QMI error; the
status words are not in that reply. A file larger than uqmi's parse buffer
holds (about 2000 bytes) fails with `"Answer too large"`.

```
ubus call uqmid.modem.wwan uim_read_transparent '{"value": "2fe2", "uim_file_path": "3f00", "uim_slot": "1"}'
{ "data": "98001032547698103214", "sw1": 144, "sw2": 0 }
```

Argument errors (`INVALID_ARGUMENT`, nothing sent):

| case | error |
|---|---|
| file id not hex, empty or over `ffff` | `Invalid file ID` |
| no `uim_file_path` | `UIM file path not set. Use --uim-file-path <path> to set it.` |
| `uim_file_path` empty, not hex, not 4 digits per id or over 8 ids | `Invalid UIM file path` |
| `uim_slot` not 1 or 2 | `Invalid UIM-Slot value. Allowed: [1,2]` |

uqmi quirks kept on purpose (same requests as uqmi):

- `uim_send_apdu` without `uim_channel_id` sends channel id 255.
- `uim_slot` and `uim_channel_id` are read with `strtoul` into an `int`, so
  `"4294967297"` is slot 1.
- An empty AID or APDU (`""`) is sent as an empty array.
- In the `uqmi` method, `--uim-slot` and `--uim-channel-id` apply to every
  command of the line wherever they stand (uqmi runs the options first),
  the last one counting; the commands stop at the first one that fails.

A logical channel belongs to the QMI client that opened it, and the modem
closes it when that client is released. uqmi released its client when it
exited, so a channel lived for one uqmi call. `uim_open_logical_channel`
therefore runs on a client of its own (`own_client`), released when the
call ends: open, APDUs on the channel and close go in one `uqmi` call
(`--uim-slot 1 --uim-channel-open <aid> --uim-channel-id <id>
--uim-apdu-send <apdu> --uim-channel-close`). This also keeps channels
that nobody closes from filling the card.

`uim_power_off` acts on the card that uqmid's own SIM state machine
watches: on a modem that sends the card status indication, uqmid sees the
card go away as it would on a hot swap (docs/hardware-test.md, phase 2,
`uim`). The fake device does not send that indication for power off/on.

### Service `wda`

`wda_set_data_format` sends one "set data format" request with the link
layer protocol from `value` and every aggregation field, taken from its
arguments or their defaults (disabled, 0); `flow_control` only when given.
It prints nothing. `wda_get_data_format` returns the whole format:

```
ubus call uqmid.modem.wwan wda_get_data_format
{
	"qos-format": false,
	"link-layer-protocol": "raw-ip",
	"data-aggregation-protocol": "qmapv5",
	"uplink-data-aggregation-max-datagrams": 11,
	"uplink-data-aggregation-max-size": 8192,
	"downlink-data-aggregation-protocol": "qmap",
	"downlink-data-aggregation-max-datagrams": 32,
	"downlink-data-aggregation-max-size": 31744,
	"download-minimum-padding": 0,
	"flow-control": true
}
```

Fixed: upstream uqmi sends an uninitialized link layer protocol when
`value` is neither `802.3` nor `raw-ip`. uqmid answers `INVALID_ARGUMENT`,
`{"error": "Invalid auth mode (valid: 802.3, raw-ip)"}` (uqmi's own text)
and sends nothing.

### Service `wds`

The WDS methods run on uqmid's main WDS client. `--start-network`,
`--stop-network` and `--set-autoconnect` are refused (see "Refused uqmi
commands"); so is a command line that holds one of them anywhere. The
parameter options `--apn`, `--auth-type`, `--username`, `--password`,
`--pdp-type` and `--no-roaming` fill the requests of `wds_create_profile`
and `wds_modify_profile`; `--ip-family`, `--profile` and `--autoconnect`
only fed `--start-network`, so they are accepted and change nothing.
`--endpoint-type` and `--endpoint-iface` fill `wds_bind_mux`. All of them
go back to uqmi's start values before each call.

A profile identifier is `<type>,<index>` with type `3gpp` or `3gpp2`
(any case) and the index as C's `strtoul` reads it (`0x10` is 16, an empty
index is 0, more than 255 is cut to its low byte). Anything else gives
`INVALID_ARGUMENT`, `{"error": "Invalid argument"}` (uqmi writes
`Invalid argument` on stderr, so the `uqmi` method has it in `stderr`, with
no output entry).

```
ubus call uqmid.modem.wwan wds_get_profile_settings '{"value": "3gpp,1"}'
{
	"apn": "internet.example",
	"pdp-type": "ipv4v6",
	"username": "user",
	"password": "secret",
	"auth": "both",
	"no-roaming": true,
	"apn-disabled": false
}

ubus call uqmid.modem.wwan wds_get_default_profile '{"value": "3gpp"}'
{ "default-profile": 2 }

ubus call uqmid.modem.wwan wds_create_profile '{"value": "3gpp", "apn": "internet.example"}'
{ "created-profile": 3 }
```

Kept as uqmi has them:

- `wds_get_current_settings` prints `domain-names` as a table of unnamed
  strings, `{"example.org","example.test"}`, which is not valid JSON once
  the modem sends any domain name (it is `{}` otherwise). The reply carries
  the same blob, so `ubus call` and the `uqmi` method give the same text as
  uqmi. Fixing it changes the output, so it is left for after phase 2.
- `wds_set_lte_attach_pdn` refuses every list: uqmi's parser wants a `,`
  after each number, the last one too, and then reads one more. Any value
  gives `{"error": "Invalid argument"}` (more than 8 numbers:
  `{"error": "Only 8 attach PDN supported"}`) and nothing is sent.
- `wds_bind_mux` and `--endpoint-iface` read their number with `strtoul`
  in base 10 (`x` is 0).

Fixed (upstream uqmi crashes, so these are tested without a golden
compare):

- a profile identifier without a type (`,1`): uqmi calls `strcasecmp` on
  NULL. uqmid refuses it like any invalid identifier,
  `{"error": "Invalid argument"}`.
- a "get profile settings" answer without the APN, user name or password
  TLV: uqmi adds a NULL string. uqmid leaves the field out, as uqmi already
  does for a missing PDP type or authentication.

`wds_set_ip_family`, `wds_bind_mux` and `wds_reset` change the client they
are sent on, so a run with one of them uses a WDS client of its own (see
Conventions, "Client state"): `uqmi --set-ip-family ipv6
--get-current-settings` answers for IPv6, and the next
`wds_get_current_settings` for IPv4 again, as with uqmi. The other WDS
commands change the modem (profiles, default profile, LTE attach list),
not the client.

### Service `wms`

SMS on the SIM (`storage` `sim`, the default) or in the modem
(`storage` `me`). `storage` is an option of `wms_list_messages`,
`wms_get_message`, `wms_get_raw_message` and `wms_delete_message`; any
other value gives `{"error": "Invalid value (sim or me)"}`. Message ids are
decimal (`strtoul`, so a leading space or `-1` pass as in uqmi); anything
else gives `{"error": "Invalid message ID"}` and sends nothing.

```
ubus call uqmid.modem.wwan wms_list_messages '{"storage": "sim"}'
{ "value": [ 0, 3, 9 ] }

ubus call uqmid.modem.wwan wms_get_message '{"value": "3"}'
{
	"smsc": "+15550100",
	"sender": "+15550123",
	"timestamp": "2025-06-15 12:30:45",
	"text": "Hello world"
}

ubus call uqmid.modem.wwan wms_get_raw_message '{"value": "3"}'
{ "value": "05 91 51 55 10 00 04 08 91 51 55 10 32 f0 ..." }

ubus call uqmid.modem.wwan wms_send_message '{"value": "Hello",
	"send_message_target": "5550142"}'
```

- `wms_list_messages` lists only unread received messages (uqmi asks the
  modem for the tag "MT not read"). Reading a message with
  `wms_get_message` or `wms_get_raw_message` usually makes the modem mark
  it read, so it drops out of the list.
- `wms_get_message` returns `smsc` (when the PDU has one), `sender` (or
  `receiver` for a stored outgoing message), `timestamp` (received only),
  `class` (when the DCS has one), `concat_ref`, `concat_part`,
  `concat_parts` (concatenated SMS), and the user data as `text` (7-bit,
  UTF-8), `data` (8-bit, hex) or `ucs-2` (hex of the UCS-2 bytes, not
  decoded). The `uqmi` method also has uqmi's `Raw text: ...` line (the
  septets) in `stderr`. A PDU uqmi can't read gives what was decoded up to
  there, and `There was an error reading message.` in `stderr`; the
  per-command method still succeeds, as uqmi exits 0.
- `wms_send_message` needs `send_message_target`
  (`{"error": "Missing argument"}`); `send_message_smsc` is optional,
  `send_message_flash` sends class 0. Numbers longer than 16 characters
  or text longer than 160 gives `{"error": "Argument too long"}`. The text
  is sent as 7-bit with each character masked to 7 bits, as uqmi does (no
  GSM alphabet mapping, no UCS-2, no concatenation). It prints nothing.
- Kept from uqmi: a 7-bit text whose last octet has room for one more
  septet (7, 15, 23, ... septets) ends in `@`, because uqmi decodes every
  octet and ignores the septet count.

Fixed (uqmi's output was not defined; tested without a golden compare):

- 7-bit user data that ends before its length, not on a septet: uqmi read
  past the end of the message. uqmid decodes only whole septets that are
  there.
- A user data header that runs past the end of the message: uqmi read
  the header from memory after it. uqmid stops at the end, keeps the
  elements read up to there and gives the read error.
- A 7-bit user data length shorter than its header: uqmi printed broken
  JSON. uqmid returns `text` `""`, as uqmi already did for 8-bit and
  UCS-2.
- An alphanumeric sender of more than about 16 characters: uqmi wrote past
  its buffer and cut the output. uqmid returns the whole sender.
- An escape followed by a character without an extension: uqmi wrote a
  lone `0xa0` byte (not UTF-8, not valid JSON). uqmid writes U+00A0 in
  UTF-8, followed by the character, as uqmi meant.
- `wms_get_raw_message` and empty 8-bit data: the string is terminated even
  when the message is empty.

None of the WMS commands changes the state of its client, so none needs a
client of its own.

### Service `tmd`

The Thermal Mitigation Device service (0x18): the parts of the modem that
can be slowed down when it gets hot (power amplifier, modem processor, ...)
and how far each is slowed. libqmi has no TMD data file; the two messages
uqmid uses are defined by hand in `data/qmi-service-tmd.json`, from the ids
in `docs/plan.md` (section 5). Both are uqmi commands too:
`--tmd-get-devices` and `--tmd-get-level <device>`.

`tmd_get_devices` sends "get mitigation device list" (0x0020) and returns
every device id in the modem's order, and the highest level of each:

```
ubus call uqmid.modem.wwan tmd_get_devices
{
	"devices": [
		"pa",
		"modem"
	],
	"max_level": {
		"pa": 3,
		"modem": 3
	}
}
```

A modem with no devices gives `{"devices": [], "max_level": {}}`. A list
cut short by the modem ends at the last whole entry. A device id that
the list names twice is named twice in both members.

`tmd_get_level` sends "get mitigation level" (0x0022) for the device id in
`value` (TLV 0x01: a one byte length and the id) and returns `level`, the
level the device is at now (reply TLV 0x10), and `mitigation`, the level
the thermal engine asked for (reply TLV 0x11; it can differ from `level`
while the device moves to it). Levels go from 0 (not slowed) up to the
device's `max_level`. A TLV the modem leaves out is left out of the reply.

```
ubus call uqmid.modem.wwan tmd_get_level '{"value": "modem"}'
{
	"level": 1,
	"mitigation": 2
}
```

The device id is `value`, as for every uqmi command that takes a value
(an earlier draft of this file called it `device`, which would clash with
uqmi's `--device` option). `value` must be 1 to 32 bytes; anything else is refused with
`INVALID_ARGUMENT`, `{"error": "Invalid device id (1 to 32 characters)"}`,
and nothing is sent. A device id the modem does not know is answered by the
modem with a QMI error, returned as for any QMI error. A modem without the
TMD service answers `NOT_SUPPORTED`, `{"error": "Not supported"}`, or
refuses the client id (`{"error": "Failed to connect to service"}`).

No TMD command changes the state of its client; both run on uqmid's main
TMD client, which is allocated at the first call.

Tested against the fake device only (`tests/fake/tmd.py`); the message
layout is checked on a modem in `docs/hardware-test.md` (phase 4, tmd).

## Changing this file

Add new methods and fields; do not rename or remove existing ones. A change
here comes in the same commit as, or before, the code that implements it.

While services are worked on in parallel (phase 2), a branch for service
`<svc>` changes only its own subsection under "Service notes". A change
anywhere else in this file (conventions, the generated table, `uqmi`) goes
to the base branch first and is merged into the service branches from
there.
