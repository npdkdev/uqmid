#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# uqmid-watch <interface> <modem> <session> [option=value ...]: started by
# the protocol handler with proto_run_command once the interface is up
# (docs/proto.md). It follows uqmid's session: when uqmid has another
# session than the one handed to netifd (one that uqmid started again by
# itself, or one that the modem set up again with other addresses), it
# hands the new addresses to netifd without taking the interface down. When
# that cannot be done, it ends: netifd then takes the interface down and
# up, and the handler's setup hands the new addresses on.
#
# The options come from the handler's setup: ifname, dhcp, dhcpv6,
# defaultroute, peerdns and zone. Without them (a handler older than this
# script) the watch only ends. Installed as /lib/netifd/uqmid-watch.sh.

. "${JSHN_SH:-/usr/share/libubox/jshn.sh}"

interface="$1"
name="$2"
handed="$3"
[ $# -ge 3 ] && shift 3 || set --
interval="${UQMID_WATCH_INTERVAL:-5}"
rundir="${UQMID_RUNDIR:-/var/run/uqmid}"
# how long DHCP gets to take the new session's address after a renew
settle="${UQMID_WATCH_SETTLE:-6}"

in_place=
ifname=
dhcp=
dhcpv6=
defaultroute=
peerdns=
zone=
for o in "$@"; do
	case "$o" in
	ifname=*|dhcp=*|dhcpv6=*|defaultroute=*|peerdns=*|zone=*)
		in_place=1
		eval "${o%%=*}=\${o#*=}"
		;;
	esac
done
[ -n "$ifname" ] || in_place=
# netifd's dhcp proto runs udhcpc with this pid file
udhcpc_pidfile="${UQMID_UDHCPC_PIDFILE:-/var/run/udhcpc-$ifname.pid}"
netifd_proto="${UQMID_NETIFD_PROTO:-/lib/netifd/netifd-proto.sh}"
handler="${UQMID_PROTO:-/lib/netifd/proto/uqmid.sh}"
# a "." of a file that is not there ends sh: check first
if [ -n "$in_place" ] && [ -r "$netifd_proto" ] && [ -r "$handler" ]; then
	. "$netifd_proto"
	INCLUDE_ONLY=1
	. "$handler"
	command -v uqmid_static_update > /dev/null || in_place=
else
	in_place=
fi

# uqmid sends an event when the session or the state changes: the watch
# wakes at once on it, and still looks every $interval seconds without one
listener=
fifo=
cleanup() {
	[ -n "$listener" ] && kill "$listener" 2> /dev/null
	[ -n "$fifo" ] && rm -f "$fifo"
	listener=
	fifo=
}
trap cleanup EXIT
trap 'cleanup; exit 0' TERM INT

alive() {
	if [ -r "/proc/$1/status" ]; then
		! grep -q '^State:[[:space:]]*Z' "/proc/$1/status"
	else
		kill -0 "$1" 2> /dev/null
	fi
}

listen_start() {
	command -v mkfifo > /dev/null || return 1
	mkdir -p "$rundir" || return 1
	fifo="$rundir/$interface.watch.$$"
	rm -f "$fifo"
	mkfifo "$fifo" || { fifo=; return 1; }
	ubus listen "uqmid.modem.$name.session" "uqmid.modem.$name.state" \
		"uqmid.modem.$name.address" > "$fifo" 2> /dev/null &
	listener=$!
	exec 3< "$fifo"
}

# waits for an event or $interval seconds; without a listener it sleeps.
# event is the event's line, empty without one
wait_a_while() {
	event=
	if [ -n "$listener" ]; then
		read -t "$interval" -r event <&3 && return 0
		# busybox read gives 1 both for the timeout and for the end of
		# the listener's output: a listener that ended leaves the sleep
		alive "$listener" && return 0
		exec 3<&-
		cleanup
	fi
	sleep "$interval"
}

# wait_address <interface> <ipv4-address|ipv6-address> <address>: waits up
# to $settle seconds for netifd to have the address on the interface
wait_address() {
	local i=0 n t a

	while [ "$i" -lt "$settle" ]; do
		sleep 1
		i=$((i + 1))
		json_load "$(ubus call "network.interface.$1" status 2> /dev/null)" 2> /dev/null || continue
		json_get_type t "$2"
		[ "$t" = array ] || continue
		json_select "$2"
		n=1
		while json_is_a "$n" object; do
			json_select "$n"
			json_get_var a address
			json_select ..
			[ "$a" = "$3" ] && return 0
			n=$((n + 1))
		done
	done
	return 1
}

# take_in_place <session>: hands the session's addresses to netifd while
# the interface stays up; fails when the watch has to end instead
take_in_place() {
	local v4= v6=

	uqmid_status "$name" || return 1
	[ "$state" = live ] && [ "$connected" = 1 ] && [ "$session" = "$1" ] || return 1
	uqmid_family ipv4 && v4="$addr"
	uqmid_family ipv6 && v6="$addr"
	# DHCPv6 (with the prefix handed to the LAN) is set up again from the start
	[ -n "$v6" ] && [ -n "$dhcpv6" ] && [ "$dhcpv6" != 0 ] && return 1

	# the families the handler set itself: one update replaces them, and
	# takes off the addresses of a family that this session does not have
	if [ "$dhcp" = 0 ] || [ -z "$dhcpv6" ] || [ "$dhcpv6" = 0 ]; then
		uqmid_static_update "$interface" "$ifname" "$name" || return 1
	fi
	# DHCP: a new lease on the new session
	if [ -n "$v4" ] && [ "$dhcp" != 0 ]; then
		[ "$leased" = "$1" ] || new_lease || return 1
		wait_address "${interface}_4" ipv4-address "$v4" || return 1
	fi
	[ -z "$v4" ] && [ "$dhcp" != 0 ] && remove_dynamic 4
	[ -z "$v6" ] && [ -n "$dhcpv6" ] && [ "$dhcpv6" != 0 ] && remove_dynamic 6
	return 0
}

# remove_dynamic 4|6: the session does not have this IP family, so the
# <interface>_4 or _6 that the setup added for the session before goes: its
# dead address and default route would stay ahead of every other way out.
# Only a dynamic interface is the setup's. When a later session has the
# family again, the watch ends (new_lease finds no <interface>_4; DHCPv6
# always starts over) and the setup adds the interface again.
remove_dynamic() {
	local dynamic=

	# not there (not added, or removed by something else): nothing to do
	json_load "$(ubus call "network.interface.${interface}_$1" status 2> /dev/null)" 2> /dev/null || return 0
	json_get_var dynamic dynamic
	[ "$dynamic" = 1 ] || return 0
	ubus call "network.interface.${interface}_$1" remove > /dev/null 2>&1 &&
		echo "uqmid: $interface has no IPv$1, ${interface}_$1 removed"
	return 0
}

# new_lease: makes the DHCP client of <interface>_4 ask for a lease again.
# The modem (DW5821E on the 2026-12-12 router test) does not answer a
# renew of the old session's lease, so udhcpc lets it go (USR2) and
# discovers again (USR1); netifd keeps <interface>_4 and the rest of the
# interface as they are. Without udhcpc's pid netifd's renew is the try.
new_lease() {
	local pid=

	[ -r "$udhcpc_pidfile" ] && read -r pid < "$udhcpc_pidfile"
	if [ -n "$pid" ] && kill -0 "$pid" 2> /dev/null; then
		[ "$released" = "$pid" ] || kill -USR2 "$pid"
		released=
		kill -USR1 "$pid"
		return
	fi
	ubus call "network.interface.${interface}_4" renew > /dev/null 2>&1
}

# release_lease: a new session is being started, so the old one and its
# address are gone. udhcpc lets the lease go now, which takes 0.1 s with
# netifd, and not only when the new session is up.
release_lease() {
	local pid=

	[ -n "$in_place" ] && [ "$dhcp" != 0 ] && [ -z "$released" ] || return 0
	[ -r "$udhcpc_pidfile" ] && read -r pid < "$udhcpc_pidfile"
	[ -n "$pid" ] && kill -USR2 "$pid" 2> /dev/null && released="$pid"
}

# early_lease <address event>: IPv4 of the next session is up while IPv6 is
# still starting (0.5 s later on the DW5821E): ask for the lease now, so
# IPv4 does not wait for IPv6. take_in_place then does the rest.
early_lease() {
	local next= family=

	[ -n "$in_place" ] && [ "$dhcp" != 0 ] || return 0
	json_load "$1" 2> /dev/null && json_select "uqmid.modem.$name.address" 2> /dev/null || return 0
	json_get_var family family
	json_get_var next session
	[ "$family" = ipv4 ] && [ -n "$next" ] && [ "$next" != "$handed" ] && new_lease && leased="$next"
}

# live_lease: the next session is up and uqmid still reads its addresses
# (the "session" event says when it has them, 0.13 s later on the DW5821E).
# udhcpc gets the lease from the modem, it need not wait for that.
live_lease() {
	[ -n "$in_place" ] && [ "$dhcp" != 0 ] && [ -z "$leased" ] || return 0
	case "$handed" in
	''|*[!0-9]*) return 0 ;;
	esac
	new_lease && leased=$((handed + 1))
}

# the session whose lease early_lease or live_lease asked for
leased=
# the udhcpc that release_lease made let its lease go
released=
listen_start
while wait_a_while; do
	case "$event" in
	*"uqmid.modem.$name.address"*)
		early_lease "$event"
		continue
		;;
	*"uqmid.modem.$name.state"*)
		# nothing to hand on before live; reading status for each of
		# these would only delay the address event behind them. A new
		# start needs its own lease, also under the same number.
		case "$event" in
		*'"state":"live"'*|*'"state": "live"'*) live_lease; continue ;;
		*'"state":"start_iface"'*|*'"state": "start_iface"'*) leased=; release_lease; continue ;;
		*) leased=; continue ;;
		esac
		;;
	esac
	json_load "$(ubus call "uqmid.modem.$name" status 2> /dev/null)" 2> /dev/null || continue
	state=
	connected=
	now=
	json_get_var state state
	json_get_var connected connected
	json_get_var now session
	# a session that is down stays with the handler: uqmid starts it
	# again (autoconnect) or the interface stays as it is (no autoconnect)
	[ "$state" = live ] && [ "$connected" = 1 ] && [ -n "$now" ] && [ "$now" != "$handed" ] || continue

	if [ -n "$in_place" ] && take_in_place "$now"; then
		echo "uqmid: $interface has a new session ($handed -> $now), addresses updated"
		handed="$now"
		continue
	fi

	echo "uqmid: $interface has a new session ($handed -> $now), restarting it"
	# the teardown that follows keeps the new session
	mkdir -p "$rundir"
	echo "$now" > "$rundir/$interface.restart"
	exit 0
done
