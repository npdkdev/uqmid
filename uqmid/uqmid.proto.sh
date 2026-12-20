#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# netifd protocol handler "uqmid": the modem's data session is run by uqmid.
# Installed as /lib/netifd/proto/uqmid.sh. /lib/netifd/proto/qmi.sh (from
# qmi.proto.sh) uses the same functions for old "proto qmi" interfaces.
# The options, error codes and the differences to qmi.sh are in docs/proto.md.

[ -n "$INCLUDE_ONLY" ] || {
	. ../netifd-proto.sh
	init_proto "$@"
}

# where the network interface of the control device is looked up; the
# tests change it, nothing else does
UQMID_SYSFS="${UQMID_SYSFS:-/sys}"
# the watch of a set up interface (uqmid.watch.sh) and the restart flag it
# leaves for the teardown
UQMID_WATCH="${UQMID_WATCH:-/lib/netifd/uqmid-watch.sh}"
UQMID_RUNDIR="${UQMID_RUNDIR:-/var/run/uqmid}"

# the options of proto qmi (OpenWrt 24.10 qmi.sh), names and types unchanged
uqmid_init_config() {
	available=1
	no_device=1
	proto_config_add_string "device:device"
	proto_config_add_string apn
	proto_config_add_string v6apn
	proto_config_add_string auth
	proto_config_add_string username
	proto_config_add_string password
	proto_config_add_string pincode
	proto_config_add_int delay
	proto_config_add_string modes
	proto_config_add_string pdptype
	proto_config_add_int profile
	proto_config_add_int v6profile
	proto_config_add_boolean dhcp
	proto_config_add_boolean dhcpv6
	proto_config_add_boolean sourcefilter
	proto_config_add_boolean delegate
	proto_config_add_boolean autoconnect
	proto_config_add_int plmn
	proto_config_add_int timeout
	proto_config_add_int mtu
	proto_config_add_defaults
}

proto_uqmid_init_config() {
	uqmid_init_config
	proto_config_add_string puk
	proto_config_add_boolean roaming
}

# uqmid_find_modem <device as configured> <device resolved>
# Sets name to the uqmid modem that has this device.
uqmid_find_modem() {
	local i=1 n d

	json_load "$(ubus call uqmid list 2>/dev/null)" 2>/dev/null || return 1
	json_get_type d modems
	[ "$d" = array ] || return 1
	json_select modems
	while json_is_a "$i" object; do
		json_select "$i"
		json_get_var n name
		json_get_var d device
		json_select ..
		if [ "$d" = "$1" ] || { [ -n "$2" ] && [ "$(readlink -f "$d")" = "$2" ]; }; then
			name="$n"
			return 0
		fi
		i=$((i + 1))
	done
	return 1
}

# uqmid_status <name>: sets state, connected, session, last_error and
# status_ifname
uqmid_status() {
	state=
	connected=
	session=
	last_error=
	status_ifname=
	json_load "$(ubus call "uqmid.modem.$1" status 2>/dev/null)" 2>/dev/null || return 1
	json_get_var state state
	json_get_var connected connected
	json_get_var session session
	json_get_var last_error last_error
	json_get_var status_ifname ifname
}

# uqmid_family ipv4|ipv6, after uqmid_status: sets addr, prefix, gateway and
# dns (space separated); fails when the family is not up
uqmid_family() {
	local t i=1 d

	addr=
	prefix=
	gateway=
	dns=
	json_get_type t "$1"
	[ "$t" = object ] || return 1
	json_select "$1"
	json_get_var addr address
	json_get_var prefix prefix
	json_get_var gateway gateway
	json_get_type t dns
	if [ "$t" = array ]; then
		json_select dns
		while json_get_var d "$i"; do
			dns="$dns $d"
			i=$((i + 1))
		done
		json_select ..
	fi
	json_select ..
	[ -n "$addr" ]
}

# uqmid_pin_retries <name>: sets pin_retries from dump
uqmid_pin_retries() {
	pin_retries=
	json_load "$(ubus call "uqmid.modem.$1" dump 2>/dev/null)" 2>/dev/null &&
		json_get_var pin_retries sim_pin_retries
}

# uqmid_static_update <interface> <ifname> <name>: one netifd update with
# the session's addresses of the families the handler sets itself (IPv4
# with dhcp 0, IPv6 without dhcpv6), as the setup hands them on. It
# replaces what was handed on before (no keep), so the watch uses it for a
# new session while the interface stays up; without any such address it
# only takes the old ones off. Uses dhcp, dhcpv6,
# defaultroute, peerdns and zone of the caller.
uqmid_static_update() {
	local a4= p4= g4= d4= a6= p6= g6= d6= d

	uqmid_status "$3" && [ "$connected" = 1 ] || return 1
	if [ -z "$dhcpv6" ] || [ "$dhcpv6" = 0 ]; then
		uqmid_family ipv6 && { a6="$addr"; p6="$prefix"; g6="$gateway"; d6="$dns"; }
	fi
	if [ "$dhcp" = 0 ]; then
		uqmid_family ipv4 && { a4="$addr"; p4="$prefix"; g4="$gateway"; d4="$dns"; }
	fi

	proto_init_update "$2" 1
	[ -n "$a6" ] && {
		proto_add_ipv6_address "$a6" "128"
		proto_add_ipv6_prefix "$a6/$p6"
		[ -n "$g6" ] && proto_add_ipv6_route "$g6" "128"
		[ "$defaultroute" = 0 ] || proto_add_ipv6_route "::0" 0 "$g6" "" "" "$a6/$p6"
	}
	[ -n "$a4" ] && {
		proto_add_ipv4_address "$a4" "$p4"
		[ -n "$g4" ] && proto_add_ipv4_route "$g4" "32"
		[ "$defaultroute" = 0 ] || proto_add_ipv4_route "0.0.0.0" 0 "$g4"
	}
	[ "$peerdns" = 0 ] || for d in $d6 $d4; do
		proto_add_dns_server "$d"
	done
	proto_add_data
	json_add_string modem "$3"
	[ -n "$zone" ] && json_add_string zone "$zone"
	proto_close_data
	proto_send_update "$1"
}

# uqmid_fail <interface> <name> <error> [block]: gives up the session
uqmid_fail() {
	[ -n "$2" ] && ubus call "uqmid.modem.$2" down > /dev/null 2>&1
	proto_notify_error "$1" "$3"
	[ -n "$4" ] && proto_block_restart "$1"
	return 1
}

# the error netifd gets for a modem that did not reach live in time
uqmid_timeout_error() {
	case "$state" in
	wait_uim)
		case "$last_error" in
		"PIN required") echo "PIN_FAILED block" ;;
		"PUK required") echo "PUK_NEEDED block" ;;
		"No SIM"|"SIM error") echo "SIM_ILLEGAL_STATE block" ;;
		*) echo "SIM_NOT_INITIALIZED block" ;;
		esac
		;;
	poweroff|poweron|netsearch) echo NETWORK_REGISTRATION_FAILED ;;
	unconfigured|resync|get_version|get_model|unresponsive|"") echo MODEM_UNRESPONSIVE ;;
	gone) echo NO_DEVICE ;;
	*) echo CALL_FAILED ;;
	esac
}

# the error netifd gets for a modem in failed
uqmid_failed_error() {
	case "$last_error" in
	*[Rr]egistration*) echo NETWORK_REGISTRATION_FAILED ;;
	*PLMN*) echo PLMN_FAILED ;;
	*"network interface"*|*"data format"*|*MTU*) echo NO_IFACE ;;
	*) echo CALL_FAILED ;;
	esac
}

# uqmid_setup <interface>: proto_<name>_setup of both protocols
uqmid_setup() {
	local interface="$1"

	local delegate ip4table ip6table sourcefilter $PROTO_DEFAULT_OPTIONS
	json_get_vars delegate ip4table ip6table sourcefilter $PROTO_DEFAULT_OPTIONS

	local apn auth delay device modes password pdptype pincode puk username v6apn
	json_get_vars apn auth delay device modes password pdptype pincode puk username v6apn

	local profile v6profile dhcp dhcpv6 autoconnect plmn timeout mtu roaming
	json_get_vars profile v6profile dhcp dhcpv6 autoconnect plmn timeout mtu roaming

	local devname ifname name state connected session setup_session last_error status_ifname pin_retries
	local first_retries limit waited=0 zone
	local addr prefix gateway dns d

	[ -n "$timeout" ] || timeout=10
	[ -n "$metric" ] || metric=0
	[ -n "$autoconnect" ] || autoconnect=1
	[ -n "$roaming" ] || roaming=1
	[ -n "$ctl_device" ] && device=$ctl_device

	[ -n "$device" ] || {
		echo "No control device specified"
		proto_notify_error "$interface" NO_DEVICE
		proto_set_available "$interface" 0
		return 1
	}

	[ -n "$delay" ] && sleep "$delay"

	d="$(readlink -f "$device")"
	[ -n "$d" ] && [ -c "$d" ] || {
		echo "The specified control device does not exist"
		proto_notify_error "$interface" NO_DEVICE
		proto_set_available "$interface" 0
		return 1
	}

	devname="$(basename "$d")"
	set -- $(ls "$UQMID_SYSFS/class/usbmisc/$devname/device/net" 2>/dev/null)
	ifname="$1"
	[ -n "$ifname" ] || {
		echo "The interface could not be found."
		proto_notify_error "$interface" NO_IFACE
		proto_set_available "$interface" 0
		return 1
	}

	ubus -t 10 wait_for uqmid > /dev/null 2>&1 || {
		echo "uqmid is not running"
		proto_notify_error "$interface" UQMID_NOT_RUNNING
		return 1
	}

	# the modem that has this device, else a new one named after the interface
	uqmid_find_modem "$device" "$d" || {
		name="$interface"
		# a modem of this name on another device makes room (it goes
		# away in the background)
		ubus list "uqmid.modem.$name" > /dev/null 2>&1 && {
			json_init
			json_add_string name "$name"
			ubus call uqmid remove_modem "$(json_dump)" > /dev/null 2>&1
			waited=0
			while ubus list "uqmid.modem.$name" > /dev/null 2>&1 && [ "$waited" -lt 10 ]; do
				sleep 1
				waited=$((waited + 1))
			done
			waited=0
		}
		json_init
		json_add_string name "$name"
		json_add_string device "$device"
		ubus call uqmid add_modem "$(json_dump)" > /dev/null 2>&1 || {
			echo "uqmid could not add $device"
			proto_notify_error "$interface" NO_DEVICE
			return 1
		}
	}
	echo "Using uqmid modem $name"

	pdptype="$(echo "$pdptype" | tr 'A-Z' 'a-z')"
	case "$pdptype" in
	ipv6|ipv4v6) ;;
	*) pdptype=ipv4 ;;
	esac

	# PIN tries before this setup: a drop means uqmid entered a wrong PIN
	uqmid_pin_retries "$name"
	first_retries="$pin_retries"

	# every option is sent, so that one removed from the config is cleared
	json_init
	json_add_string apn "$apn"
	json_add_string v6apn "$v6apn"
	json_add_string auth "$auth"
	json_add_string username "$username"
	json_add_string password "$password"
	json_add_string pin "$pincode"
	json_add_string puk "$puk"
	json_add_string pdptype "$pdptype"
	json_add_string profile "$profile"
	json_add_string v6profile "$v6profile"
	json_add_string modes "$modes"
	# plmn: "0" is automatic; not set, the selection stays (as qmi.sh)
	[ -n "$plmn" ] && json_add_string plmn "$plmn"
	json_add_int timeout "$timeout"
	json_add_boolean roaming "$roaming"
	json_add_boolean autoconnect "$autoconnect"
	[ -n "$mtu" ] && json_add_int mtu "$mtu"
	ubus call "uqmid.modem.$name" configure "$(json_dump)" > /dev/null 2>&1 || {
		echo "uqmid refused the configuration"
		proto_notify_error "$interface" CONFIGURE_FAILED
		proto_block_restart "$interface"
		return 1
	}

	ubus call "uqmid.modem.$name" up > /dev/null 2>&1 || {
		echo "uqmid could not start the session"
		uqmid_fail "$interface" "$name" NO_DEVICE
		return 1
	}

	echo "Waiting for the session"
	limit=$((2 * timeout + 20))
	# a modem that does not answer yet is still booting (the DW5821E's QMI
	# answers 30-60 s after power on): those seconds, up to boot_grace, do
	# not count against the limit
	boot_grace="${UQMID_BOOT_GRACE:-90}"
	booting=0
	while :; do
		uqmid_status "$name"
		case "$state" in
		resync|unresponsive)
			[ "$booting" -lt "$boot_grace" ] && booting=$((booting + 1))
			;;
		live)
			# live and not yet connected: the addresses are being read
			[ "$connected" = 1 ] && break
			;;
		failed)
			echo "Modem failed: $last_error"
			uqmid_fail "$interface" "$name" "$(uqmid_failed_error)"
			return 1
			;;
		gone)
			echo "Modem removed"
			uqmid_fail "$interface" "$name" NO_DEVICE
			return 1
			;;
		wait_uim)
			case "$last_error" in
			"PIN required")
				[ -n "$pincode" ] || {
					echo "PIN not specified but required"
					uqmid_fail "$interface" "$name" PIN_NOT_SPECIFIED block
					return 1
				}
				uqmid_pin_retries "$name"
				[ -n "$pin_retries" ] && [ "$pin_retries" -lt 2 ] && {
					echo "PIN verify count value is $pin_retries, uqmid enters a PIN only with 2 or more"
					uqmid_fail "$interface" "$name" PIN_TRIES_BELOW_LIMIT block
					return 1
				}
				[ -n "$first_retries" ] || first_retries="$pin_retries"
				[ -n "$pin_retries" ] && [ "$pin_retries" -lt "$first_retries" ] && {
					echo "Unable to verify PIN"
					uqmid_fail "$interface" "$name" PIN_FAILED block
					return 1
				}
				;;
			"PUK required")
				[ -n "$puk" ] || {
					echo "SIM locked PUK required"
					uqmid_fail "$interface" "$name" PUK_NEEDED block
					return 1
				}
				;;
			esac
			;;
		esac

		if [ "$timeout" != 0 ] && [ $((waited - booting)) -ge "$limit" ]; then
			echo "No session after $waited seconds, modem in ${state:-no state}: $last_error"
			set -- $(uqmid_timeout_error)
			uqmid_fail "$interface" "$name" "$@"
			return 1
		fi
		sleep 1
		waited=$((waited + 1))
	done

	[ -n "$status_ifname" ] && ifname="$status_ifname"
	# the session whose addresses netifd gets; the watch restarts the
	# interface when uqmid has another one
	setup_session="$session"
	echo "Setting up $ifname"

	proto_init_update "$ifname" 1
	proto_set_keep 1
	proto_add_data
	json_add_string modem "$name"
	proto_close_data
	proto_send_update "$interface"

	zone="$(fw3 -q network "$interface" 2>/dev/null)"

	uqmid_status "$name"
	uqmid_family ipv6 && {
		if [ -z "$dhcpv6" ] || [ "$dhcpv6" = 0 ]; then
			proto_init_update "$ifname" 1
			proto_set_keep 1
			proto_add_ipv6_address "$addr" "128"
			proto_add_ipv6_prefix "$addr/$prefix"
			[ -n "$gateway" ] && proto_add_ipv6_route "$gateway" "128"
			[ "$defaultroute" = 0 ] || proto_add_ipv6_route "::0" 0 "$gateway" "" "" "$addr/$prefix"
			[ "$peerdns" = 0 ] || for d in $dns; do
				proto_add_dns_server "$d"
			done
			[ -n "$zone" ] && {
				proto_add_data
				json_add_string zone "$zone"
				proto_close_data
			}
			proto_send_update "$interface"
		else
			json_init
			json_add_string name "${interface}_6"
			json_add_string ifname "@$interface"
			[ "$pdptype" = ipv4v6 ] && json_add_string iface_464xlat "0"
			json_add_string proto "dhcpv6"
			[ -n "$ip6table" ] && json_add_string ip6table "$ip6table"
			proto_add_dynamic_defaults
			# RFC 7278: Extend an IPv6 /64 Prefix to LAN
			json_add_string extendprefix 1
			[ "$delegate" = 0 ] && json_add_boolean delegate "0"
			[ "$sourcefilter" = 0 ] && json_add_boolean sourcefilter "0"
			[ -n "$zone" ] && json_add_string zone "$zone"
			json_close_object
			ubus call network add_dynamic "$(json_dump)"
		fi
	}

	uqmid_status "$name"
	uqmid_family ipv4 && {
		if [ "$dhcp" = 0 ]; then
			proto_init_update "$ifname" 1
			proto_set_keep 1
			proto_add_ipv4_address "$addr" "$prefix"
			[ -n "$gateway" ] && proto_add_ipv4_route "$gateway" "32"
			[ "$defaultroute" = 0 ] || proto_add_ipv4_route "0.0.0.0" 0 "$gateway"
			[ "$peerdns" = 0 ] || for d in $dns; do
				proto_add_dns_server "$d"
			done
			[ -n "$zone" ] && {
				proto_add_data
				json_add_string zone "$zone"
				proto_close_data
			}
			proto_send_update "$interface"
		else
			json_init
			json_add_string name "${interface}_4"
			json_add_string ifname "@$interface"
			json_add_string proto "dhcp"
			[ -n "$ip4table" ] && json_add_string ip4table "$ip4table"
			proto_add_dynamic_defaults
			[ -n "$zone" ] && json_add_string zone "$zone"
			json_close_object
			ubus call network add_dynamic "$(json_dump)"
		fi
	}

	# the options let the watch hand a new session on without a restart
	[ -n "$setup_session" ] && [ -x "$UQMID_WATCH" ] &&
		proto_run_command "$interface" "$UQMID_WATCH" "$interface" "$name" "$setup_session" \
			"ifname=$ifname" "dhcp=$dhcp" "dhcpv6=$dhcpv6" \
			"defaultroute=$defaultroute" "peerdns=$peerdns" "zone=$zone"
	return 0
}

# uqmid_teardown <interface>: stops the session; the modem stays in uqmid
uqmid_teardown() {
	local interface="$1"
	local device name d restart flagged= state connected session last_error status_ifname

	json_get_vars device
	[ -n "$ctl_device" ] && device=$ctl_device

	echo "Stopping network $interface"

	d="$(readlink -f "$device" 2>/dev/null)"
	# the watch ended for a new session: keep it, the setup that netifd
	# runs next hands it on
	restart="$UQMID_RUNDIR/$interface.restart"
	[ -f "$restart" ] && {
		read -r flagged < "$restart"
		rm -f "$restart"
	}
	uqmid_find_modem "$device" "$d" && {
		if [ -n "$flagged" ] && uqmid_status "$name" && [ "$state" = live ] &&
			[ "$connected" = 1 ] && [ "$session" = "$flagged" ]; then
			echo "Keeping the new session $session of $name"
		else
			ubus call "uqmid.modem.$name" down > /dev/null 2>&1
		fi
	}

	# as qmi.sh; netifd refuses updates during a teardown and logs
	# "Permission denied" for it (docs/proto.md)
	proto_init_update "*" 0
	proto_send_update "$interface"
}

proto_uqmid_setup() {
	uqmid_setup "$1"
}

proto_uqmid_teardown() {
	uqmid_teardown "$1"
}

[ -n "$INCLUDE_ONLY" ] || {
	add_protocol uqmid
}
