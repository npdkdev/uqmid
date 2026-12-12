#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Install check of the uqmid and uqmi packages on a real OpenWrt rootfs.
#
#   scripts/check-install.sh <rootfs.tar.gz> <package dir>
#   scripts/check-install.sh --static <package dir>
#
# <rootfs.tar.gz> is openwrt-<version>-x86-64-rootfs.tar.gz from
# downloads.openwrt.org (checked against the directory's sha256sums), and
# <package dir> holds the uqmid and uqmi packages built for x86_64 by
# scripts/build-sdk.sh with the SDK of the same release (.ipk for 24.10,
# .apk for 25.12). The rootfs's own package manager (opkg or apk) runs in a
# chroot, so the packages must be for the host's architecture (x86_64);
# packages for other targets get the --static checks only (.ipk, or .apk
# read with apk-tools 3: $APK or the "apk" in PATH): the files, uqmi's
# dependency on uqmid, the client, the init script, and uqmid's install
# script (restart of a running uqmid on an upgrade, then ifup).
#
# The package feeds are the rootfs's own (/etc/opkg/distfeeds.conf or
# /etc/apk/repositories.d/distfeeds.list), mirrored into the rootfs with only
# the files needed: indexes and their signatures are checked by the package
# manager as on a router. Needs root for chroot (or runs itself under
# "unshare -rm"), curl, and network access to downloads.openwrt.org.
#
# Scenarios:
#   1. migrate: upstream uqmi and luci-proto-qmi installed from the feeds,
#      then the uqmid and uqmi packages: our uqmi replaces upstream's, its
#      files change owner, nothing of upstream's uqmi is left, the package
#      manager offers no "upgrade" back to upstream, the binaries load, a
#      smoke test with ubusd, uqmid and the client.
#   2. back: the steps of docs/migration.md to go back to upstream uqmi;
#      upstream's files are back, uqmid is gone.
#   3. fresh: the packages on a rootfs that never had uqmi.
#
# Files from phase 3 that are not merged yet (the client, qmi.sh, the init
# script's path) are reported as "MISSING (phase 3)". They fail the check
# unless ALLOW_MISSING_PHASE3=1.
#
# KEEP=1 keeps the work directory.

set -u

if [ "${1:-}" = --static ]; then
	mode=static
	pkgdir=$(cd "$2" && pwd)
else
	mode=install
	rootfs_tgz=$(readlink -f "$1")
	pkgdir=$(cd "$2" && pwd)
fi

# a mount namespace of its own (and a user namespace when not root), so
# the mounts in the rootfs go away with the check
if [ "$mode" = install ] && [ -z "${CHECK_INSTALL_NS:-}" ]; then
	if [ "$(id -u)" = 0 ]; then
		CHECK_INSTALL_NS=1 exec unshare -m "$0" "$@"
	else
		CHECK_INSTALL_NS=1 exec unshare -rm "$0" "$@"
	fi
fi

fails=0
missing=0
pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*"; fails=$((fails + 1)); }
phase3() {
	echo "MISSING (phase 3): $*"
	missing=$((missing + 1))
}
note() { echo "  $*"; }

work=$(mktemp -d)
cleanup() {
	for m in "$work"/*/root/dev/* "$work"/*/root/dev "$work"/*/root/proc; do
		umount -l "$m" 2>/dev/null
	done
	[ -n "${KEEP:-}" ] && { echo "work directory: $work"; return; }
	rm -rf --one-file-system "$work"
}
trap cleanup EXIT

# --- static checks on the package files ---------------------------------

# ipk: tar.gz with control.tar.gz and data.tar.gz inside
ipk_files() {
	d=$(mktemp -d -p "$work")
	tar -xzf "$1" -C "$d" ./data.tar.gz ./control.tar.gz
	tar -tzf "$d/data.tar.gz" | sed -n 's|^\./||p' | grep -v '/$'
}

ipk_control() {
	d=$(mktemp -d -p "$work")
	tar -xzf "$1" -C "$d" ./control.tar.gz
	tar -xzOf "$d/control.tar.gz" ./control
}

ipk_extract() {
	d=$(mktemp -d -p "$work")
	tar -xzf "$1" -C "$d" ./data.tar.gz
	tar -xzf "$d/data.tar.gz" -C "$d"
	echo "$d"
}

# the client links libubus; the old uqmi, which opens the device, does not
needs_libubus() {
	readelf -d "$1" 2>/dev/null | grep -q 'NEEDED.*\[libubus\.so'
}

check_files() { # check_files <what> <file list file> <path>...
	what=$1 list=$2
	shift 2
	for f in "$@"; do
		if grep -qx "$f" "$list"; then
			pass "$what has /$f"
		else
			case "$f" in
			lib/netifd/proto/qmi.sh)
				phase3 "$what has no /$f (uqmid/qmi.proto.sh, branch phase3-proto)" ;;
			*) fail "$what has no /$f" ;;
			esac
		fi
	done
}

check_client() { # check_client <path to uqmi binary>
	if [ ! -f "$1" ]; then
		fail "no uqmi binary"
	elif needs_libubus "$1"; then
		pass "/sbin/uqmi is the ubus client (links libubus)"
	else
		phase3 "/sbin/uqmi does not link libubus: still the uqmi that opens the device (branch phase3-client)"
	fi
}

check_init() { # check_init <root>
	cmd=$(sed -n 's/.*procd_set_param command \([^ ]*\).*/\1/p' "$1/etc/init.d/uqmid" | head -n 1)
	if [ -n "$cmd" ] && [ -x "$1$cmd" ]; then
		pass "/etc/init.d/uqmid starts $cmd, which the package installs"
	else
		phase3 "/etc/init.d/uqmid starts '$cmd', which is not installed (the package has /usr/sbin/uqmid; uqmid/uqmid.init.sh, branch phase3-proto)"
	fi
}

# check_upgrade_script <what> <script file>: an upgrade replaces
# /usr/sbin/uqmid while the old daemon keeps running from the deleted file,
# so uqmid's install script restarts a running uqmid and brings the modem
# interfaces up again, on a live system only, and still runs
# default_postinst (the init script enabled and started)
check_upgrade_script() {
	if [ ! -s "$2" ]; then
		fail "$1: none"
		return
	fi
	if sh -n "$2" 2>"$work/sh-n.err"; then
		pass "$1 is valid sh"
	else
		fail "$1 is not valid sh: $(cat "$work/sh-n.err")"
	fi
	grep -q 'default_postinst' "$2" &&
		pass "$1 runs default_postinst" ||
		fail "$1 does not run default_postinst"
	if grep -q 'IPKG_INSTROOT' "$2" &&
		grep -q 'pidof uqmid' "$2" &&
		grep -q '/etc/init\.d/uqmid restart' "$2" &&
		grep -q 'network\.interface dump' "$2" &&
		grep -q '^[[:space:]]*ifup ' "$2"; then
		pass "$1 restarts a running uqmid and calls ifup for the modem interfaces"
	else
		fail "$1 does not restart a running uqmid and call ifup"
	fi
}

static_ipk() { # static_ipk <package dir>
	for p in uqmid uqmi; do
		ipk=$(find "$1" -name "${p}_*.ipk" | head -n 1)
		if [ -z "$ipk" ]; then
			fail "no ${p}_*.ipk under $1"
			return
		fi
		eval "ipk_$p=\$ipk"
	done
	echo "== static: $(basename "$ipk_uqmid") $(basename "$ipk_uqmi")"
	ipk_files "$ipk_uqmid" > "$work/uqmid.files"
	ipk_files "$ipk_uqmi" > "$work/uqmi.files"
	check_files uqmid "$work/uqmid.files" usr/sbin/uqmid \
		lib/netifd/proto/uqmid.sh lib/netifd/uqmid-watch.sh etc/hotplug.d/usbmisc/01-uqmid \
		etc/init.d/uqmid
	check_files uqmi "$work/uqmi.files" sbin/uqmi lib/netifd/proto/qmi.sh
	if ipk_control "$ipk_uqmi" | grep -q '^Depends:.*\buqmid\b'; then
		pass "uqmi depends on uqmid"
	else
		fail "uqmi does not depend on uqmid"
	fi
	d=$(ipk_extract "$ipk_uqmi")
	check_client "$d/sbin/uqmi"
	d=$(ipk_extract "$ipk_uqmid")
	check_init "$d"
	# opkg runs postinst, whose default_postinst sources postinst-pkg
	d=$(mktemp -d -p "$work")
	tar -xzf "$ipk_uqmid" -C "$d" ./control.tar.gz
	tar -xzf "$d/control.tar.gz" -C "$d"
	cat "$d/postinst" "$d/postinst-pkg" > "$work/uqmid.postinst" 2>/dev/null
	check_upgrade_script "uqmid postinst" "$work/uqmid.postinst"
}

# apk: read with apk-tools 3 ($APK or the "apk" in PATH, e.g. an SDK's
# staging_dir/host/bin/apk), as in check-package-size.sh
apk_extract() {
	d=$(mktemp -d -p "$work")
	${APK:-apk} extract --allow-untrusted --destination "$d" "$1" >/dev/null
	echo "$d"
}

static_apk() { # static_apk <package dir>
	for p in uqmid uqmi; do
		apk=$(find "$1" -name "${p}-[0-9]*.apk" | head -n 1)
		if [ -z "$apk" ]; then
			fail "no ${p}-*.apk under $1"
			return
		fi
		eval "apk_$p=\$apk"
	done
	echo "== static: $(basename "$apk_uqmid") $(basename "$apk_uqmi")"
	d_uqmid=$(apk_extract "$apk_uqmid")
	d_uqmi=$(apk_extract "$apk_uqmi")
	(cd "$d_uqmid" && find . -type f -o -type l | sed 's|^\./||') > "$work/uqmid.files"
	(cd "$d_uqmi" && find . -type f -o -type l | sed 's|^\./||') > "$work/uqmi.files"
	check_files uqmid "$work/uqmid.files" usr/sbin/uqmid \
		lib/netifd/proto/uqmid.sh lib/netifd/uqmid-watch.sh etc/hotplug.d/usbmisc/01-uqmid \
		etc/init.d/uqmid
	check_files uqmi "$work/uqmi.files" sbin/uqmi lib/netifd/proto/qmi.sh
	if ${APK:-apk} adbdump "$apk_uqmi" |
		sed -n '/^  depends:/,/^  [a-z]/p' | grep -qx '    - uqmid'; then
		pass "uqmi depends on uqmid"
	else
		fail "uqmi does not depend on uqmid"
	fi
	check_client "$d_uqmi/sbin/uqmi"
	check_init "$d_uqmid"
	# apk runs post-install on a fresh install and post-upgrade on an
	# upgrade; adbdump prints each as a YAML block ("  post-install: |")
	for sc in post-install post-upgrade; do
		${APK:-apk} adbdump "$apk_uqmid" | awk -v sc="$sc" '
			$0 ~ "^  " sc ": [|]" { on = 1; next }
			on && /^    / { sub(/^    /, ""); print; next }
			on && /^ *$/ { print ""; next }
			on { exit }' > "$work/uqmid.$sc"
		check_upgrade_script "uqmid $sc" "$work/uqmid.$sc"
	done
}

if [ "$mode" = static ]; then
	if find "$pkgdir" -name 'uqmid-[0-9]*.apk' | grep -q .; then
		static_apk "$pkgdir"
	else
		static_ipk "$pkgdir"
	fi
	echo "== $fails failed, $missing missing (phase 3)"
	[ "$fails" = 0 ] || exit 1
	[ "$missing" = 0 ] || [ "${ALLOW_MISSING_PHASE3:-}" = 1 ] || exit 1
	exit 0
fi

# --- the rootfs ---------------------------------------------------------

# new_root <name>: unpack the rootfs into $work/<name>/root
new_root() {
	R=$work/$1/root
	mkdir -p "$R"
	tar -xzf "$rootfs_tgz" -C "$R" || { echo "cannot unpack $rootfs_tgz"; exit 1; }
	mkdir -p "$R/tmp" "$R/proc" "$R/dev"
	mount -t proc proc "$R/proc" || { echo "cannot mount /proc in the rootfs"; exit 1; }
	# a /dev of its own, with only the host's character devices the
	# package managers use bound into it
	mount -t tmpfs tmpfs "$R/dev" || { echo "cannot mount /dev in the rootfs"; exit 1; }
	for n in null zero urandom random; do
		: > "$R/dev/$n"
		mount --bind "/dev/$n" "$R/dev/$n"
	done
	mkdir -p "$R/tmp/feeds" "$R/tmp/ours" "$R/tmp/run" "$R/tmp/lock"
	cp "$pkgdir"/*.ipk "$pkgdir"/*.apk "$R/tmp/ours/" 2>/dev/null
	setup_feeds
}

in_root() { # in_root <command>: run in the chroot
	env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/tmp chroot "$R" /bin/sh -c "$1"
}

fetch() { # fetch <url> <file>
	curl -fsS --retry 3 -o "$2" "$1"
}

# pm: opkg or apk, from the rootfs
pm=
tar -tzf "$rootfs_tgz" ./bin/opkg >/dev/null 2>&1 && pm=opkg
[ -z "$pm" ] && tar -tzf "$rootfs_tgz" ./usr/bin/apk >/dev/null 2>&1 && pm=apk
[ -n "$pm" ] || { echo "no opkg or apk in $rootfs_tgz"; exit 1; }

# the feeds: indexes downloaded once into $work/feeds/<n>, then copied into
# each rootfs; package files downloaded when a step needs them
mkdir -p "$work/feeds"
case $pm in
opkg)
	tar -xzf "$rootfs_tgz" -C "$work" ./etc/opkg/distfeeds.conf
	awk '/^src/ { print $2, $3 }' "$work/etc/opkg/distfeeds.conf" > "$work/feeds.list"
	while read -r n url; do
		mkdir -p "$work/feeds/$n"
		fetch "$url/Packages.gz" "$work/feeds/$n/Packages.gz" &&
			fetch "$url/Packages.sig" "$work/feeds/$n/Packages.sig" ||
			{ echo "cannot fetch the index of $url"; exit 1; }
	done < "$work/feeds.list"
	;;
apk)
	tar -xzf "$rootfs_tgz" -C "$work" ./etc/apk/repositories.d/distfeeds.list
	i=0
	grep '^http' "$work/etc/apk/repositories.d/distfeeds.list" | while read -r url; do
		i=$((i + 1))
		echo "feed$i ${url%/packages.adb}"
	done > "$work/feeds.list"
	while read -r n url; do
		mkdir -p "$work/feeds/$n"
		fetch "$url/packages.adb" "$work/feeds/$n/packages.adb" &&
			fetch "$url/index.json" "$work/feeds/$n/index.json" ||
			{ echo "cannot fetch the index of $url"; exit 1; }
	done < "$work/feeds.list"
	;;
esac

setup_feeds() {
	while read -r n url; do
		mkdir -p "$R/tmp/feeds/$n"
		cp "$work/feeds/$n"/* "$R/tmp/feeds/$n/"
	done < "$work/feeds.list"
	case $pm in
	opkg)
		awk '{ print "src/gz " $1 " file:///tmp/feeds/" $1 }' "$work/feeds.list" \
			> "$R/etc/opkg/distfeeds.conf"
		in_root "opkg update" > "$work/opkg-update.log" 2>&1 ||
			{ cat "$work/opkg-update.log"; fail "opkg update on the mirrored feeds"; exit 1; }
		;;
	apk)
		awk '{ print "/tmp/feeds/" $1 "/packages.adb" }' "$work/feeds.list" \
			> "$R/etc/apk/repositories.d/distfeeds.list"
		in_root "apk update" > "$work/apk-update.log" 2>&1 ||
			{ cat "$work/apk-update.log"; fail "apk update on the mirrored feeds"; exit 1; }
		;;
	esac
}

# fetch_pkg <name>: download one package of the feeds into every rootfs's
# mirror (opkg checks its SHA256sum, apk its signature)
fetch_pkg() {
	while read -r n url; do
		case $pm in
		opkg)
			f=$(gzip -dc "$work/feeds/$n/Packages.gz" |
				awk -v p="$1" '/^Package: / { m = ($2 == p) } m && /^Filename: / { print $2; exit }')
			;;
		apk)
			v=$(sed -n "s/^ *\"$1\": \"\\(.*\\)\",\\{0,1\\}\$/\\1/p" "$work/feeds/$n/index.json" | head -n 1)
			f=${v:+$1-$v.apk}
			;;
		esac
		[ -n "$f" ] || continue
		[ -f "$work/feeds/$n/$f" ] || fetch "$url/$f" "$work/feeds/$n/$f" || return 1
		for r in "$work"/*/root; do
			cp "$work/feeds/$n/$f" "$r/tmp/feeds/$n/"
		done
		return 0
	done < "$work/feeds.list"
	echo "  $1 is in no feed"
	return 1
}

# install <args>: install with the feeds, fetching the packages it needs
install() {
	case $pm in
	opkg)
		# opkg names one missing file at a time, as it reaches it
		i=0
		while [ $i -lt 50 ]; do
			i=$((i + 1))
			miss=$(in_root "opkg install --download-only $1" 2>&1 |
				sed -n 's|.*copy_file: ///tmp/feeds/[^/]*/\([^:]*\): No such file.*|\1|p' |
				sort -u)
			[ -n "$miss" ] || break
			for f in $miss; do
				fetch_pkg "${f%%_*}" || return 1
			done
		done
		in_root "rm -f /*.ipk /tmp/*.ipk 2>/dev/null; opkg install $1"
		;;
	apk)
		need=$(in_root "apk add --allow-untrusted --simulate $1" 2>&1 |
			sed -n 's/^([0-9]*\/[0-9]*) \(Installing\|Upgrading\|Downgrading\|Replacing\) \([^ ]*\) .*/\2/p')
		for p in $need; do
			# our own packages come from /tmp/ours, not from the feeds
			case "$1" in
			*/tmp/ours/*)
				case " $ours_names " in *" $p "*) continue ;; esac ;;
			esac
			fetch_pkg "$p" || return 1
		done
		in_root "apk add --allow-untrusted $1"
		;;
	esac
}

pkg_version() { # pkg_version <name>
	case $pm in
	opkg) in_root "opkg list-installed $1" | awk -v p="$1" '$1 == p { print $3 }' ;;
	apk) in_root "apk info -e -v $1" | sed "s/^$1-//" ;;
	esac
}

pkg_files() { # pkg_files <name>: installed files, without the leading /
	case $pm in
	opkg) in_root "opkg files $1" | sed -n 's|^/||p' ;;
	# apk's own list of the package's files is not one of them
	apk) in_root "apk info -L $1" | grep -v -e 'contains:$' -e '^$' |
		sed 's|^/||' | grep -v '^lib/apk/packages/' ;;
	esac
}

owner() { # owner <path>
	case $pm in
	opkg) in_root "opkg search $1" | awk '{ print $1 }' ;;
	apk) in_root "apk info -W $1" | sed -n 's/.* is owned by \(.*\)$/\1/p' |
		sed 's/-[0-9][^-]*-r[0-9]*$//' ;;
	esac
}

sums() { # sums <file list> <out>: md5 of each file in the rootfs
	while read -r f; do
		if [ -f "$R/$f" ]; then
			echo "$(md5sum < "$R/$f" | cut -d' ' -f1) $f"
		else
			echo "absent $f"
		fi
	done < "$1" > "$2"
}

case $pm in
opkg)
	ours=$(ls "$pkgdir"/uqmid_*.ipk "$pkgdir"/uqmi_*.ipk 2>/dev/null)
	;;
apk)
	ours=$(ls "$pkgdir"/uqmid-[0-9]*.apk "$pkgdir"/uqmi-[0-9]*.apk 2>/dev/null)
	;;
esac
[ "$(echo "$ours" | wc -w)" = 2 ] || { echo "need one uqmid and one uqmi package in $pkgdir, found: $ours"; exit 1; }
ours_in_root=$(for f in $ours; do echo "/tmp/ours/$(basename "$f")"; done | tr '\n' ' ')
ours_names="uqmid uqmi"
[ "$pm" = opkg ] && static_ipk "$pkgdir"

# smoke <with client?>: ubusd, uqmid and the client in the rootfs
smoke() {
	# Wait until ubusd answers, and until uqmid's object is there, instead
	# of fixed sleeps. Stop the two by pid, not killall: /proc is the
	# host's, so killall would also stop another run's ubusd.
	in_root "mkdir -p /var/run/ubus; ubusd >/dev/null 2>&1 & ubusd_pid=\$!
		n=0; until ubus list >/dev/null 2>&1 || [ \$n -ge 20 ]; do sleep 1; n=\$((n+1)); done
		uqmi -d /dev/cdc-wdm0 --get-versions > /tmp/c1.out 2>/tmp/c1.err; echo \$? > /tmp/c1.rc
		uqmid >/tmp/uqmid.log 2>&1 & uqmid_pid=\$!
		n=0; until ubus list uqmid >/dev/null 2>&1 || [ \$n -ge 20 ]; do sleep 1; n=\$((n+1)); done
		ubus call uqmid list > /tmp/list.out 2>&1; echo \$? > /tmp/list.rc
		uqmi -d /dev/cdc-wdm0 --get-versions > /tmp/c2.out 2>/tmp/c2.err; echo \$? > /tmp/c2.rc
		kill \$uqmid_pid \$ubusd_pid 2>/dev/null; wait; true"
	if [ "$(cat "$R/tmp/list.rc")" = 0 ]; then
		pass "uqmid starts with the rootfs's ubusd: 'ubus call uqmid list' answers"
	else
		fail "'ubus call uqmid list' in the rootfs: $(cat "$R/tmp/list.out" "$R/tmp/uqmid.log")"
	fi
	if ! needs_libubus "$R/sbin/uqmi"; then
		phase3 "client smoke test skipped: /sbin/uqmi is not the client yet"
		return
	fi
	if [ "$(cat "$R/tmp/c1.rc")" = 2 ] && grep -q 'Failed to connect to uqmid' "$R/tmp/c1.err"; then
		pass "client without uqmid: 'Failed to connect to uqmid', exit 2"
	else
		fail "client without uqmid: exit $(cat "$R/tmp/c1.rc"), $(cat "$R/tmp/c1.err")"
	fi
	if [ "$(cat "$R/tmp/c2.rc")" = 2 ] && grep -q 'Failed to open device' "$R/tmp/c2.err"; then
		pass "client with uqmid and no modem: 'Failed to open device', exit 2"
	else
		fail "client with uqmid and no modem: exit $(cat "$R/tmp/c2.rc"), $(cat "$R/tmp/c2.err")"
	fi
}

loads() { # loads <path>: musl's loader resolves every library
	ld=$(cd "$R" && ls lib/ld-musl-*.so.1 | head -n 1)
	if out=$(in_root "/$ld --list /$1" 2>&1) && ! echo "$out" | grep -q 'not found\|Error'; then
		pass "/$1 loads: $(echo "$out" | awk '{ print $1 }' | grep -v ld-musl | tr '\n' ' ')"
	else
		fail "/$1 does not load: $out"
	fi
}

# --- 1. migrate ---------------------------------------------------------

echo "== migrate ($pm): upstream uqmi, then uqmid and uqmi"
new_root migrate
install "uqmi luci-proto-qmi" > "$work/migrate-upstream.log" 2>&1 ||
	{ cat "$work/migrate-upstream.log"; fail "installing upstream uqmi"; exit 1; }
up_version=$(pkg_version uqmi)
pkg_files uqmi > "$work/upstream.files"
sums "$work/upstream.files" "$work/upstream.sums"
note "upstream uqmi $up_version: $(tr '\n' ' ' < "$work/upstream.files")"

if install "$ours_in_root" > "$work/migrate-ours.log" 2>&1; then
	pass "uqmid and uqmi install over upstream uqmi"
else
	cat "$work/migrate-ours.log"
	fail "installing uqmid and uqmi over upstream uqmi"
fi
sed 's/^/  | /' "$work/migrate-ours.log"
v=$(pkg_version uqmi)
if [ -n "$v" ] && [ "$v" != "$up_version" ]; then
	pass "uqmi is now $v (was $up_version)"
else
	fail "uqmi is '$v' (upstream $up_version)"
fi
pkg_files uqmid > "$work/uqmid.inst"
pkg_files uqmi > "$work/uqmi.inst"
check_files uqmid "$work/uqmid.inst" usr/sbin/uqmid lib/netifd/proto/uqmid.sh lib/netifd/uqmid-watch.sh \
	etc/hotplug.d/usbmisc/01-uqmid etc/init.d/uqmid
check_files uqmi "$work/uqmi.inst" sbin/uqmi lib/netifd/proto/qmi.sh
while read -r s f; do
	if grep -qx "$f" "$work/uqmi.inst"; then
		o=$(owner "/$f")
		n=$(md5sum < "$R/$f" | cut -d' ' -f1)
		if [ "$o" = uqmi ] && [ "$n" != "$s" ]; then
			pass "/$f replaced, owned by the new uqmi"
		else
			fail "/$f: owner '$o', same content as upstream: $([ "$n" = "$s" ] && echo yes || echo no)"
		fi
	elif [ -e "$R/$f" ]; then
		fail "/$f from upstream uqmi is left behind"
	elif [ "$f" = lib/netifd/proto/qmi.sh ]; then
		phase3 "/$f from upstream uqmi was removed and nothing replaces it: old 'proto qmi' configs stop working until qmi.proto.sh is merged"
	else
		pass "/$f from upstream uqmi is gone"
	fi
done < "$work/upstream.sums"
case $pm in
opkg) up=$(in_root "opkg list-upgradable" | awk '$1 == "uqmi"') ;;
apk) up=$(in_root "apk upgrade --simulate" 2>&1 | grep -E ' (Upgrading|Downgrading|Replacing) uqmi ') ;;
esac
if [ -z "$up" ]; then
	pass "the feeds offer no other uqmi to upgrade to"
else
	fail "the feeds would change uqmi again: $up"
fi
for k in kmod-usb-net-qmi-wwan wwan; do
	[ -n "$(pkg_version $k)" ] && pass "$k (upstream uqmi's dependency) is still installed" ||
		fail "$k was removed with upstream uqmi"
done
if [ -n "$(pkg_version luci-proto-qmi)" ]; then
	pass "luci-proto-qmi (depends on uqmi) is still installed"
else
	fail "luci-proto-qmi was removed"
fi
if ls "$R"/etc/rc.d/S*uqmid >/dev/null 2>&1; then
	pass "the init script is enabled ($(cd "$R/etc/rc.d" && ls S*uqmid))"
else
	fail "the init script is not enabled in /etc/rc.d"
fi
loads usr/sbin/uqmid
loads sbin/uqmi
check_init "$R"
smoke

# --- 2. back to upstream uqmi --------------------------------------------

echo "== back ($pm): the steps of docs/migration.md"
case $pm in
opkg)
	fetch_pkg uqmi &&
	in_root "opkg remove --force-depends uqmi && opkg install uqmi && opkg remove uqmid" \
		> "$work/back.log" 2>&1
	;;
apk)
	fetch_pkg uqmi &&
	in_root "apk add 'uqmi<2026' && apk del uqmid" > "$work/back.log" 2>&1
	;;
esac
rc=$?
sed 's/^/  | /' "$work/back.log"
if [ $rc = 0 ]; then
	pass "going back ran"
else
	fail "going back failed (rc $rc)"
fi
v=$(pkg_version uqmi)
[ "$v" = "$up_version" ] && pass "uqmi is $v again" || fail "uqmi is '$v', not $up_version"
sums "$work/upstream.files" "$work/back.sums"
if cmp -s "$work/upstream.sums" "$work/back.sums"; then
	pass "upstream uqmi's files are back, same content"
else
	fail "upstream uqmi's files differ: $(diff "$work/upstream.sums" "$work/back.sums" | tr '\n' ' ')"
fi
[ -z "$(pkg_version uqmid)" ] && pass "uqmid is removed" || fail "uqmid is still installed"
left=$(cd "$R" && ls usr/sbin/uqmid lib/netifd/proto/uqmid.sh lib/netifd/uqmid-watch.sh etc/hotplug.d/usbmisc/01-uqmid etc/init.d/uqmid etc/rc.d/*uqmid 2>/dev/null)
[ -z "$left" ] && pass "no uqmid file is left" || fail "left behind: $left"
[ -n "$(pkg_version luci-proto-qmi)" ] && pass "luci-proto-qmi is still installed" || fail "luci-proto-qmi was removed"

# --- 3. fresh -------------------------------------------------------------

echo "== fresh ($pm): uqmid and uqmi on a rootfs without uqmi"
new_root fresh
if install "$ours_in_root" > "$work/fresh.log" 2>&1; then
	pass "uqmid and uqmi install on a rootfs without uqmi"
else
	cat "$work/fresh.log"
	fail "installing uqmid and uqmi on a rootfs without uqmi"
fi
pkg_files uqmid > "$work/uqmid.fresh"
pkg_files uqmi > "$work/uqmi.fresh"
check_files uqmid "$work/uqmid.fresh" usr/sbin/uqmid lib/netifd/proto/uqmid.sh lib/netifd/uqmid-watch.sh \
	etc/hotplug.d/usbmisc/01-uqmid etc/init.d/uqmid
check_files uqmi "$work/uqmi.fresh" sbin/uqmi lib/netifd/proto/qmi.sh
for k in kmod-usb-net-qmi-wwan wwan libtalloc; do
	[ -n "$(pkg_version $k)" ] && pass "$k came as a dependency" || fail "$k is not installed"
done

echo "== $fails failed, $missing missing (phase 3)"
[ "$fails" = 0 ] || exit 1
[ "$missing" = 0 ] || [ "${ALLOW_MISSING_PHASE3:-}" = 1 ] || exit 1
exit 0
