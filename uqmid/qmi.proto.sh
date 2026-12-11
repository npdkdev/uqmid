#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# netifd protocol handler "qmi" for uqmid: old "proto qmi" interfaces are
# handed to uqmid, with the options of OpenWrt's qmi.sh. Installed as
# /lib/netifd/proto/qmi.sh, next to uqmid.sh, whose functions it uses.
# It never runs uqmi: uqmid is the only program that opens the device.
# See docs/proto.md.

[ -n "$INCLUDE_ONLY" ] || {
	. ../netifd-proto.sh
	init_proto "$@"
}

# uqmid.sh's functions, without registering its own protocol
_qmi_include_only="$INCLUDE_ONLY"
INCLUDE_ONLY=1
. ./uqmid.sh
INCLUDE_ONLY="$_qmi_include_only"

proto_qmi_init_config() {
	uqmid_init_config
}

proto_qmi_setup() {
	uqmid_setup "$1"
}

proto_qmi_teardown() {
	uqmid_teardown "$1"
}

[ -n "$INCLUDE_ONLY" ] || {
	add_protocol qmi
}
