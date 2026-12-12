#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# uqmid-watch <interface> <modem> <session>: started by the protocol handler
# with proto_run_command once the interface is up (docs/proto.md). It ends
# when uqmid has another session than the one handed to netifd: one that
# uqmid started again by itself, or one that the modem set up again with
# other addresses. netifd then takes the interface down and up, and the
# handler's setup hands the new addresses on. Installed as
# /lib/netifd/uqmid-watch.sh.

. "${JSHN_SH:-/usr/share/libubox/jshn.sh}"

interface="$1"
name="$2"
session="$3"
interval="${UQMID_WATCH_INTERVAL:-5}"
rundir="${UQMID_RUNDIR:-/var/run/uqmid}"

while sleep "$interval"; do
	json_load "$(ubus call "uqmid.modem.$name" status 2>/dev/null)" 2>/dev/null || continue
	state=
	connected=
	now=
	json_get_var state state
	json_get_var connected connected
	json_get_var now session
	# a session that is down stays with the handler: uqmid starts it
	# again (autoconnect) or the interface stays as it is (no autoconnect)
	[ "$state" = live ] && [ "$connected" = 1 ] && [ -n "$now" ] && [ "$now" != "$session" ] || continue

	echo "uqmid: $interface has a new session ($session -> $now), restarting it"
	# the teardown that follows keeps the new session
	mkdir -p "$rundir"
	echo "$now" > "$rundir/$interface.restart"
	exit 0
done
