#!/bin/sh
# Check the size of one file inside a built OpenWrt package.
# usage: scripts/check-package-size.sh PACKAGE PATH_IN_PACKAGE MAX_BYTES BIN_DIR
# Works with .ipk (tar.gz with data.tar.gz inside). Prints the size.
set -e
pkg=$1 file=$2 max=$3 bin=$4
ipk=$(find "$bin" -name "${pkg}_*.ipk" | head -n 1)
if [ -z "$ipk" ]; then
	echo "no ${pkg}_*.ipk under $bin" >&2
	find "$bin" -name "${pkg}*" >&2
	exit 1
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
tar -xzf "$ipk" -C "$tmp"
tar -xzf "$tmp/data.tar.gz" -C "$tmp" "./$file"
size=$(wc -c < "$tmp/$file")
echo "$ipk: /$file is $size bytes (budget $max)"
[ "$size" -le "$max" ]
