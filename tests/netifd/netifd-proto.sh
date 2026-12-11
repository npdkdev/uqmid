# SPDX-License-Identifier: GPL-2.0-or-later
# Test stand-in for netifd's /lib/netifd/netifd-proto.sh.
#
# It offers the functions a protocol handler calls, with the same arguments
# as netifd's, and writes one line per call to $NETIFD_LOG: the function
# name and its arguments, separated by tabs. proto_send_update writes the
# ifname, link state and data object as JSON (built with jshn between
# proto_init_update and proto_send_update, as netifd's own is). Nothing is sent to
# a real netifd.
#
# Environment: NETIFD_LOG (the log file), JSHN_SH (libubox's jshn.sh).

PROTO_DEFAULT_OPTIONS="defaultroute peerdns metric"
. "$JSHN_SH"

_netifd_log() {
	local IFS='	'
	printf '%s\n' "$*" >> "$NETIFD_LOG"
}

_netifd_config() {
	_NETIFD_CONFIG="$_NETIFD_CONFIG $1:$2"
}

# "name:type hint" (as "device:device") is recorded as name
proto_config_add_int() { _netifd_config "${1%%:*}" int; }
proto_config_add_string() { _netifd_config "${1%%:*}" string; }
proto_config_add_boolean() { _netifd_config "${1%%:*}" boolean; }
proto_config_add_array() { _netifd_config "${1%%:*}" array; }

proto_config_add_defaults() {
	proto_config_add_boolean defaultroute
	proto_config_add_boolean peerdns
	proto_config_add_boolean renew
	proto_config_add_int metric
}

proto_add_dynamic_defaults() {
	[ -n "$defaultroute" ] && json_add_boolean defaultroute "$defaultroute"
	[ -n "$peerdns" ] && json_add_boolean peerdns "$peerdns"
	[ -n "$metric" ] && json_add_int metric "$metric"
}

proto_init_update() {
	_netifd_log proto_init_update "$@"
	json_init
	json_add_string ifname "$1"
	json_add_boolean link-up "$2"
}

proto_set_keep() { _netifd_log proto_set_keep "$@"; }
proto_add_dns_server() { _netifd_log proto_add_dns_server "$@"; }
proto_add_dns_search() { _netifd_log proto_add_dns_search "$@"; }
proto_add_ipv4_address() { _netifd_log proto_add_ipv4_address "$@"; }
proto_add_ipv6_address() { _netifd_log proto_add_ipv6_address "$@"; }
proto_add_ipv4_route() { _netifd_log proto_add_ipv4_route "$@"; }
proto_add_ipv6_route() { _netifd_log proto_add_ipv6_route "$@"; }
proto_add_ipv6_prefix() { _netifd_log proto_add_ipv6_prefix "$@"; }

# the data object is kept in jshn, as netifd's own does
proto_add_data() {
	json_add_object data
}

proto_close_data() {
	json_close_object
}

proto_send_update() {
	_netifd_log proto_send_update "$1" "$(json_dump)"
}

proto_notify_error() {
	local interface="$1"; shift
	_netifd_log proto_notify_error "$interface" "$@"
}

proto_block_restart() { _netifd_log proto_block_restart "$@"; }
proto_set_available() { _netifd_log proto_set_available "$@"; }
proto_run_command() { _netifd_log proto_run_command "$@"; }
proto_kill_command() { _netifd_log proto_kill_command "$@"; }

init_proto() {
	proto="$1"; shift
	cmd="$1"; shift

	case "$cmd" in
	dump)
		add_protocol() {
			no_device=0
			available=0
			_NETIFD_CONFIG=
			eval "proto_$1_init_config"
			json_init
			json_add_string name "$1"
			json_add_array config
			for _c in $_NETIFD_CONFIG; do
				json_add_array ""
				json_add_string "" "${_c%%:*}"
				json_add_string "" "${_c#*:}"
				json_close_array
			done
			json_close_array
			json_add_boolean no-device "$no_device"
			json_add_boolean available "$available"
			json_dump
		}
		;;
	setup|teardown)
		interface="$1"; shift
		data="$1"; shift
		ifname="$1"; shift

		add_protocol() {
			[ "$proto" = "$1" ] || return 0
			json_load "$data"
			eval "proto_$1_$cmd \"\$interface\" \"\$ifname\""
		}
		;;
	esac
}
