#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Marks the netifd interfaces of a QMI control device available when the
# device appears and unavailable when it goes, for proto uqmid and for old
# proto qmi interfaces (handed to uqmid by qmi.sh). uqmid itself notices a
# device that goes and comes back. Installed as
# /etc/hotplug.d/usbmisc/01-uqmid (cdc-wdm nodes are usbmisc devices).

[ "$ACTION" = add ] || [ "$ACTION" = remove ] || exit 0
case "$DEVNAME" in
cdc-wdm[0-9]*) ;;
*) exit 0 ;;
esac

. /lib/functions.sh
. /lib/netifd/netifd-proto.sh

uqmid_hotplug_iface() {
	local cfg="$1"
	local proto device

	config_get proto "$cfg" proto
	case "$proto" in
	uqmid|qmi) ;;
	*) return 0 ;;
	esac
	config_get device "$cfg" device
	[ -n "$device" ] || return 0

	# the device may be named through a link (/dev/serial/by-id/...)
	[ "$device" = "/dev/$DEVNAME" ] ||
		[ "$(readlink -f "$device" 2>/dev/null)" = "/dev/$DEVNAME" ] ||
		return 0

	if [ "$ACTION" = add ]; then
		proto_set_available "$cfg" 1
	else
		proto_set_available "$cfg" 0
	fi
}

config_load network
config_foreach uqmid_hotplug_iface interface
