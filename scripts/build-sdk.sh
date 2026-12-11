#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build the uqmid package with an unpacked OpenWrt SDK.
#
#   scripts/build-sdk.sh <sdk dir> [package...]
#
# The SDK's own feeds (base and packages, at the commits the SDK was built
# from) give the dependencies; this tree is added as the "uqmid" feed with a
# src-link. Packages end up in <sdk dir>/bin/packages/<arch>/uqmid/.
#
# Getting an SDK: download openwrt-sdk-<version>-<target>-..._musl.Linux-x86_64
# .tar.zst from downloads.openwrt.org/releases/<version>/targets/<target>/,
# check it against that directory's sha256sums and unpack it.
# Targets used for testing: armsr/armv8 (aarch64_generic) and ramips/mt7621
# (mipsel_24kc).

set -e

sdk=$(cd "$1" && pwd)
shift
pkgs=${*:-uqmid}
top=$(cd "$(dirname "$0")/.." && pwd)

cd "$sdk"

# only the feeds uqmid needs: base for libubox/ubus/json-c, packages for
# libtalloc. base is cloned shallow at its tag, not in full.
grep -E '^src-git(-full)? (base|packages) ' feeds.conf.default |
	sed 's/^src-git-full /src-git /' > feeds.conf
echo "src-link uqmid $top/openwrt" >> feeds.conf

./scripts/feeds update -a
./scripts/feeds install -p uqmid -a

for p in $pkgs; do
	echo "CONFIG_PACKAGE_$p=m" >> .config
done
make defconfig

for p in $pkgs; do
	make "package/$p/compile" V=s -j"$(nproc)"
done

ls -l bin/packages/*/uqmid/
