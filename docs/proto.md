# netifd protocol handlers: `proto uqmid` and the `qmi.sh` hand-over

uqmid runs the modem's data session; netifd only asks for it. Two protocol
handlers do that, with the same code:

| file in the source | installed as | package | protocol |
|---|---|---|---|
| `uqmid/uqmid.proto.sh` | `/lib/netifd/proto/uqmid.sh` | `uqmid` | `uqmid` |
| `uqmid/qmi.proto.sh` | `/lib/netifd/proto/qmi.sh` | `uqmi` (replaces upstream's) | `qmi` |
| `uqmid/uqmid.hotplug.sh` | `/etc/hotplug.d/usbmisc/01-uqmid` | `uqmid` | both |
| `uqmid/uqmid.init.sh` | `/etc/init.d/uqmid` | `uqmid` | - |
| `uqmid/uqmid.watch.sh` | `/lib/netifd/uqmid-watch.sh` | `uqmid` | both |

`qmi.sh` sources `uqmid.sh` from the same directory (with `INCLUDE_ONLY`,
so `uqmid.sh` does not register its own protocol) and registers `qmi` with
the same functions. Old configs with `option proto 'qmi'`, LuCI's QMI page
and `wwan.sh` (which sources `qmi.sh` and calls `proto_qmi_setup` with
`ctl_device` set) keep working. Neither handler ever runs `uqmi`: uqmid is
the only program that opens the device.

The hotplug script is for usbmisc events (`cdc-wdm*` nodes). The plan's
package table says `/etc/hotplug.d/usb/`; the `usb` events carry no
`cdc-wdm` name, so the package installs it under `usbmisc`.

## Options

Both protocols take every option of OpenWrt 24.10's `qmi.sh`, with the same
names and types; `uqmid` adds two.

| option | default | goes to uqmid as | notes |
|---|---|---|---|
| `device` | - | `add_modem` `device` | a link (`/dev/serial/by-id/...`) is fine; `ctl_device` (set by `wwan.sh`) wins |
| `apn`, `v6apn` | `""` | `configure` `apn`, `v6apn` | |
| `auth` | `""` | `auth` | `none`, `pap`, `chap`, `both` |
| `username`, `password` | `""` | `username`, `password` | |
| `pincode` | `""` | `pin` | |
| `puk` (uqmid only) | `""` | `puk` | |
| `pdptype` | `ip` | `pdptype` | `ip` (sent as `ipv4`), `ipv6`, `ipv4v6`; any case |
| `profile`, `v6profile` | `""` | `profile`, `v6profile` | sent as strings |
| `modes` | `""` | `modes` | |
| `plmn` | - | `plmn` | `0` is automatic; sent only when set, so without it the selection stays, as `qmi.sh` |
| `timeout` | `10` | `timeout` (int) | also sets how long setup waits, below |
| `autoconnect` | `1` | `autoconnect` (bool) | |
| `roaming` (uqmid only) | `1` | `roaming` (bool) | |
| `mtu` | - | `mtu` (int) | sent only when set; uqmid sets it on the interface |
| `delay` | - | - | seconds to sleep before anything else |
| `dhcp` | `1` | - | IPv4: `0` puts uqmid's addresses on the interface, else a `<interface>_4` DHCP interface is added |
| `dhcpv6` | `0` | - | IPv6: `1` adds a `<interface>_6` DHCPv6 interface, else uqmid's addresses |
| `sourcefilter`, `delegate`, `ip4table`, `ip6table`, `defaultroute`, `peerdns`, `metric` | as `qmi.sh` | - | on the dynamic interfaces and routes, as `qmi.sh` |

Every string option but `plmn` is sent on every setup, an unset one as
`""`, so an option removed from the config is cleared in uqmid (`configure`
keeps a missing argument). uqmid refuses a value of the wrong form (an APN
over 100 bytes, a username or password over 255 bytes, an unknown `auth` or
`modes` word, a profile outside 1 to 255, a `plmn` that is not 0 or 5 or 6
digits); setup then fails with `CONFIGURE_FAILED`. The values go through jshn, so quotes and backslashes
in an APN or password reach uqmid as they are.

## Setup

1. Check `device` (`NO_DEVICE`), sleep `delay`, check that the node is a
   character device (`NO_DEVICE`) and has a network interface in
   `/sys/class/usbmisc/<node>/device/net` (`NO_IFACE`), as `qmi.sh`.
2. Wait up to 10 s for uqmid on ubus (`UQMID_NOT_RUNNING`).
3. Use the uqmid modem whose device is this one (by path or through links).
   If there is none, add one named after the interface; a modem of that
   name on another device is removed first.
4. `configure` with every option, then `up`.
5. Read `status` every second until the modem is `live` and `connected`
   (uqmid has read the session's addresses). Gives up at once
   when the modem is `failed` or `gone` or the SIM needs a PIN or PUK it
   cannot get (below), else after `2 * timeout + 20` seconds (no limit with
   `timeout` 0). Seconds in which the modem is still `resync` or
   `unresponsive` (a modem booting after power on, up to
   `UQMID_BOOT_GRACE`, default 90) do not count against that limit. On giving up it calls `down`, so uqmid stops trying, and
   reports the error to netifd.
6. Hand the interface to netifd: the interface name from `status` (from
   sysfs in the tests), `data` `{"modem": "<uqmid name>"}`, then IPv6 and
   IPv4 as `qmi.sh` does, from `status` instead of `--get-current-settings`.
7. Start the watch (below) with `proto_run_command`, with the `session`
   number of `status` whose addresses netifd got.

Teardown calls `down` on the modem and leaves it in uqmid, so other users
(OneManager, `uqmi`) keep it. It also sends the empty update that `qmi.sh`
sends (`proto_init_update "*" 0`); netifd refuses every update during a
teardown and logs `notify_proto ... (Permission denied)` for it, with
`qmi.sh` as with this handler. The link goes down all the same.

An `ifup` on an interface that is up runs the teardown and the setup right
after it. uqmid's `status` says `stop_iface`, not `live`, until the modem
answered the stop, and `connected` only once the new session's addresses
are read, so the setup waits for the new session and hands its addresses
on (on the router of the 2026-12-12 test, the setup took the old session
while it was being stopped and `wwan_4` got no address).

## The watch

`uqmid-watch.sh <interface> <modem> <session> [option=value ...]` runs as
the interface's protocol task (netifd stops it with the interface). The
setup passes `ifname`, `dhcp`, `dhcpv6`, `defaultroute`, `peerdns` and
`zone`. It follows uqmid's session: when the modem is `live` and
`connected` with another `session` than the one handed to netifd, it hands
the new session's addresses on while the interface stays up:

- IPv6, and IPv4 with `dhcp` 0: one netifd update with the new addresses,
  routes and DNS servers (`uqmid_static_update` in the handler). It has no
  `keep`, so it replaces the addresses handed on before. A family that the
  new session does not have loses its address, routes and DNS servers: with
  IPv4 on DHCP and no IPv6 in the new session the update is empty.
- IPv4 with DHCP: the DHCP client of `<interface>_4` asks for a lease
  again. The modem of the router test (DW5821E) does not answer a renew of
  the old session's lease, so the watch sends udhcpc `USR2` (release) and
  `USR1` (discover), using its pid file `/var/run/udhcpc-<ifname>.pid`;
  without it, it asks netifd for a `renew`. The release goes out on the
  `state` event `start_iface`, while the new session is being started (netifd
  needs about 0.1 seconds for it). It then waits up to 6 seconds
  for `<interface>_4` to have the session's address. It asks for the lease
  before uqmid has read the session's addresses, and not again after that:
  on the `state` event `live` (0.13 seconds earlier on the DW5821E), and
  with `ipv4v6` on the `address` event, when IPv4 is up and IPv6 is still
  starting (0.5 seconds earlier).
- No IPv4 in the new session (the network gave only IPv6) and `dhcp` not 0:
  the watch removes `<interface>_4` (`ubus call
  network.interface.<interface>_4 remove`), when its status says `dynamic`.
  netifd would keep the address and default route of the session before, and
  that dead route stays ahead of any other IPv4 way out (router of
  2026-12-20: no IPv4 although the CLAT on IPv6 was up). An interface that
  is not there is no error, and one from the config is left alone. When a
  later session has IPv4 again there is no `<interface>_4` to ask for a
  lease, so the watch ends as below and the setup adds it again.
- No IPv6 in the new session and `dhcpv6` 1: `<interface>_6` is removed in
  the same way.

When that does not work (the update is refused, DHCP does not get the new
address, or IPv6 runs on DHCPv6, whose prefix goes to the LAN), or when the
setup passed no options, the watch writes the new number to
`/var/run/uqmid/<interface>.restart` and exits. netifd takes an interface
down whose protocol task ended and brings it up again; the teardown then
sees the flag for the current session and keeps the session (no `down`),
and the setup hands its addresses on. The `<interface>_4` and `_6` DHCP
interfaces are added again, so DHCP asks for a lease on the new session.

The watch listens for uqmid's `uqmid.modem.<modem>.session`, `.state` and
`.address` events (`ubus listen` into a fifo next to the flag) and reads `status` when
one comes, and every 5 seconds without one. The listener and the fifo go
when netifd stops the watch.

A new session is one that uqmid started again by itself (after the
network dropped it, `autoconnect`) or one that the modem set up again with
other settings (uqmid checks them, see `status` in docs/ubus-api.md). On
the router of the 2026-12-12 test, a mode change (`uqmi
--set-network-modes lte`) left the interface with the old address and no
data for minutes. With the restart the internet was back about 10 seconds
after uqmid had the new session (the watch looked every 5 seconds, then
netifd took the interface down and up); with the update in place and the
event it is back within 1 to 2 seconds, and `<interface>` keeps its uptime
(router test 2026-12-12 19:31: radio off and on, two mode changes). A
session that is down, or a modem that `failed` or is `gone`, does not end
the watch: uqmid starts the session again, or the interface stays as it
is.

## Errors

| error | when | restart blocked |
|---|---|---|
| `NO_DEVICE` | no `device`, the node is missing, uqmid cannot add it, `up` refused, the modem `gone` | no |
| `NO_IFACE` | no network interface for the node; the modem `failed` setting up the interface or data format | no |
| `UQMID_NOT_RUNNING` | uqmid not on ubus after 10 s (new) | no |
| `CONFIGURE_FAILED` | uqmid refused `configure` (new) | yes |
| `PIN_NOT_SPECIFIED` | the SIM wants a PIN and `pincode` is not set | yes |
| `PIN_TRIES_BELOW_LIMIT` | the SIM wants a PIN and has fewer than 2 tries left | yes |
| `PIN_FAILED` | the PIN tries went down during setup (wrong PIN), or the SIM still wants the PIN at the end | yes |
| `PUK_NEEDED` | the SIM wants the PUK and `puk` is not set (or still wants it at the end) | yes |
| `SIM_ILLEGAL_STATE` | the SIM is absent or in error at the end | yes |
| `SIM_NOT_INITIALIZED` | still waiting for the SIM at the end, for no known reason | yes |
| `NETWORK_REGISTRATION_FAILED` | not registered at the end, or the modem `failed` on registration (uqmid's `timeout`, counted from `up`) | no |
| `PLMN_FAILED` | the modem `failed` setting the PLMN | no |
| `MODEM_UNRESPONSIVE` | the modem was still in `resync`, `unresponsive` or reading its information at the end (new) | no |
| `CALL_FAILED` | registered but no session at the end, or the modem `failed` for another reason | no |

"At the end" means when the time in step 5 runs out. uqmid itself gives up
on registration after `timeout` seconds from `up` and goes `failed`, so the
handler's own limit only catches a modem stuck elsewhere. An `ifup` after a
failure calls `up` again, which starts the modem over.

## Differences to `qmi.sh`

- The PIN: uqmid enters it once, and only with 2 or more tries left
  (`qmi.sh` stopped below 3). A wrong PIN is not entered again in that
  setup; the next `ifup` enters it once more if 2 tries are left.
- `autoconnect` defaults to on for every `pdptype` (`qmi.sh`: only for
  `ip`). It is uqmid's reconnect with backoff, not the modem's autoconnect
  flag, which some firmware mishandled for IPv6.
- `ipv4v6`: the interface comes up when one family is up (uqmid goes
  `live`); `last_error` in `status` names the family that did not start.
  `qmi.sh` failed the whole setup.
- `mtu` is set by uqmid, not with `ip link`.
- No `cid_4`, `pdh_4`, `cid_6`, `pdh_6` in the interface data: the session
  belongs to uqmid.
- After a reconnect or a session change with new addresses the interface
  gets the new ones (the watch), in place or with a restart. `qmi.sh` left
  static addresses as they were.
- When uqmid restarts (procd respawns it), its modems are gone and the
  interfaces have to be brought up again (`ifup`).

## Tests

`tests/test_proto.py` runs both handlers under busybox `sh` against uqmid
and the fake device, with `tests/netifd/` in place of netifd:
`netifd-proto.sh` records what the handler hands to netifd, `ubus` records
every call and passes the uqmid ones to the test's ubusd, and `uqmi` fails
the test if it is ever run. `UQMID_SYSFS` points the interface lookup at a
directory of the test; nothing else sets it. `UQMID_WATCH` and
`UQMID_RUNDIR` point at the watch script and the flag directory of the
test, and `UQMID_WATCH_INTERVAL` makes the watch look more often.
`UQMID_NETIFD_PROTO` and `UQMID_PROTO` point the watch at the test's
`netifd-proto.sh` and handler, `UQMID_UDHCPC_PIDFILE` at a process that
stands in for udhcpc, `UQMID_WATCH_SETTLE` shortens the wait for the DHCP
lease, and the `ubus` stand-in answers an interface's `status` from
`$NETIFD_STATUS_DIR/<interface>` when the test wrote one (`remove` deletes
it; without one the interface is not found, as with ubus).
