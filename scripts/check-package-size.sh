#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Check the size of one file inside a built OpenWrt package.
# usage: scripts/check-package-size.sh PACKAGE PATH_IN_PACKAGE MAX_BYTES BIN_DIR
#
# Works with .ipk (OpenWrt 24.10: a tar.gz with data.tar.gz inside) and
# .apk (OpenWrt 25.12: read with apk-tools 3, $APK or the "apk" in PATH,
# e.g. an SDK's staging_dir/host/bin/apk). Prints the size.
set -e
pkg=$1 file=$2 max=$3 bin=$4
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# the package name is followed by "_" in .ipk and by "-<version>" in .apk,
# so uqmi never matches uqmid
ipk=$(find "$bin" -name "${pkg}_*.ipk" | head -n 1)
apk=$(find "$bin" -name "${pkg}-[0-9]*.apk" | head -n 1)
if [ -n "$ipk" ]; then
	f=$ipk
	tar -xzf "$ipk" -C "$tmp"
	tar -xzf "$tmp/data.tar.gz" -C "$tmp" "./$file"
elif [ -n "$apk" ]; then
	f=$apk
	${APK:-apk} extract --allow-untrusted --destination "$tmp" "$apk"
else
	echo "no ${pkg}_*.ipk or ${pkg}-*.apk under $bin" >&2
	find "$bin" -name "${pkg}*" >&2
	exit 1
fi
size=$(wc -c < "$tmp/$file")
echo "$f: /$file is $size bytes (budget $max)"
[ "$size" -le "$max" ]
