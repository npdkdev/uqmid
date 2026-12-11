# SPDX-License-Identifier: GPL-2.0-or-later
# Test stand-in for OpenWrt's /lib/functions.sh: only the UCI helpers the
# hotplug script uses. config_load <name> reads $UCI_CONFIG_DIR/<name>,
# written as shell: "config <type> <section>" and "option <name> <value>".

config() {
	_CONFIG_SECTION="$2"
	_CONFIG_SECTIONS="$_CONFIG_SECTIONS $2"
	eval "CONFIG_${2}_TYPE=\$1"
}

option() {
	eval "CONFIG_${_CONFIG_SECTION}_${1}=\$2"
}

config_load() {
	_CONFIG_SECTIONS=
	. "$UCI_CONFIG_DIR/$1"
}

config_get() {
	eval "$1=\${CONFIG_${2}_${3}}"
}

config_foreach() {
	local cb="$1" type="$2" s t
	for s in $_CONFIG_SECTIONS; do
		eval "t=\$CONFIG_${s}_TYPE"
		[ -z "$type" ] || [ "$t" = "$type" ] || continue
		"$cb" "$s"
	done
}
