#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build the uqmid and uqmi packages with an unpacked OpenWrt SDK.
#
#   scripts/build-sdk.sh <sdk dir>
#
# The SDK's own feeds (base and packages, at the commits the SDK was built
# from) give the dependencies; this tree is added as the "uqmid" feed with a
# src-link. Both packages come from one source directory, openwrt/uqmid.
# They end up in <sdk dir>/bin/packages/<arch>/uqmid/: .ipk files with an
# opkg SDK (OpenWrt 24.10), .apk files with an apk SDK (25.12 and later).
#
# Getting an SDK: download openwrt-sdk-<version>-<target>-..._musl.Linux-x86_64
# .tar.zst from downloads.openwrt.org/releases/<version>/targets/<target>/,
# check it against that directory's sha256sums and unpack it.
# Targets used for testing: armsr/armv8 (aarch64_generic), ramips/mt7621
# (mipsel_24kc) and x86/64 (x86_64, for the install check).
#
# Rebuilding after a change:
#   make -C <sdk dir> package/uqmid/clean package/uqmid/compile

set -e

sdk=$(cd "$1" && pwd)
top=$(cd "$(dirname "$0")/.." && pwd)

cd "$sdk"

# only the feeds uqmid needs: base for libubox/ubus/json-c and the kernel
# modules, packages for libtalloc. base is cloned shallow at its tag, not in
# full. 25.12 writes options before the name ("src-git --root=package base").
grep -E '^src-git(-full)? (--[^ ]+ )*(base|packages) ' feeds.conf.default |
	sed 's/^src-git-full /src-git /' > feeds.conf
echo "src-link uqmid $top/openwrt" >> feeds.conf

./scripts/feeds update -a
# -p uqmid: the base feed has a package "uqmi" too (upstream's); take ours
./scripts/feeds install -p uqmid -a
# the 25.12 feeds script does not follow the dependencies into base
./scripts/feeds install libubox libubus libblobmsg-json libjson-c libtalloc wwan

echo "CONFIG_PACKAGE_uqmid=m" >> .config
echo "CONFIG_PACKAGE_uqmi=m" >> .config
make defconfig

make package/uqmid/compile V=s -j"$(nproc)"

ls -l bin/packages/*/uqmid/
