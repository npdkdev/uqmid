#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# build-zig.sh: build uqmid and uqmi for an aarch64 musl router (ImmortalWrt
# 25.12.2 rockchip/armv8) on a host without the OpenWrt SDK, macOS included,
# with zig as the cross compiler. Gives bare stripped binaries in
# build/zig/out, not packages: for a quick test on the router (copy them
# over an installed release); releases still come from scripts/build-sdk.sh.
#
# Needs: zig, cmake, perl, curl, gh (GitHub CLI), llvm-readelf and
# llvm-strip (Homebrew llvm: LLVM_BIN=/opt/homebrew/opt/llvm/bin), and the
# router's libraries, read over ssh from ROUTER (default root@192.168.1.1)
# once and kept in .deps/zig/router-lib.
#
# The headers come from the sources of the versions on the router (set
# below); the router's .so files are stripped to their program headers, so
# scripts/zig-stub-so.sh makes link stubs with the same SONAMEs and symbols.
set -eu

cd "$(dirname "$0")/.."
TOP=$PWD
Z=$TOP/.deps/zig
BUILD=$TOP/build/zig
ROUTER=${ROUTER:-root@192.168.1.1}
SSH=${SSH:-ssh -o ConnectTimeout=8 -o BatchMode=yes}
LLVM_BIN=${LLVM_BIN:-/opt/homebrew/opt/llvm/bin}
export LLVM_READELF=${LLVM_READELF:-$LLVM_BIN/llvm-readelf}

# what the router has (apk info -v): libubox20260213-2026.06.19~7dd12784,
# libubus20251202-2026.06.28~24864e78, libjson-c5-0.18, libtalloc-2.4.2
LIBUBOX_REV=${LIBUBOX_REV:-7dd12784}
UBUS_REV=${UBUS_REV:-24864e78}
JSONC_TAG=${JSONC_TAG:-json-c-0.18-20240915}
TALLOC_TAG=${TALLOC_TAG:-talloc-2.4.2}
ROUTER_LIBS="/lib/libubox.so.20260213 /lib/libubus.so.20251202
/lib/libblobmsg_json.so.20260213 /usr/lib/libjson-c.so.5.4.0
/usr/lib/libtalloc.so.2"

mkdir -p "$Z/src" "$Z/bin" "$Z/router-lib" "$Z/sysroot/include/libubox" \
	"$Z/sysroot/include/json-c" "$Z/sysroot/lib"

# the compiler and archiver cmake gets
cat > "$Z/bin/zcc" <<'E'
#!/bin/sh
# PIE as OpenWrt builds it: shared library data goes through the GOT, no copy
# relocations against the link stubs; clang lacks some GCC warning options
exec zig cc -target aarch64-linux-musl -fPIE -pie -Wno-unknown-warning-option "$@"
E
printf '#!/bin/sh\nexec zig ar "$@"\n' > "$Z/bin/zar"
printf '#!/bin/sh\nexec zig ranlib "$@"\n' > "$Z/bin/zranlib"
chmod +x "$Z/bin/zcc" "$Z/bin/zar" "$Z/bin/zranlib"

# headers, once
I=$Z/sysroot/include
if [ ! -f "$I/libubus.h" ]; then
	cd "$Z/src"
	for r in "libubox $LIBUBOX_REV" "ubus $UBUS_REV"; do
		set -- $r
		sha=$(gh api "repos/openwrt/$1/commits/$2" --jq .sha)
		gh api "repos/openwrt/$1/tarball/$sha" > "$1.tgz"
		rm -rf "$1"; mkdir "$1"; tar -xzf "$1.tgz" -C "$1" --strip-components 1
	done
	curl -sSfL -o json-c.tgz "https://github.com/json-c/json-c/archive/refs/tags/$JSONC_TAG.tar.gz"
	rm -rf json-c; mkdir json-c; tar -xzf json-c.tgz -C json-c --strip-components 1
	curl -sSfL -o talloc.h "https://raw.githubusercontent.com/samba-team/samba/$TALLOC_TAG/lib/talloc/talloc.h"
	cp libubox/*.h "$I/libubox/"
	cp ubus/libubus.h ubus/ubusmsg.h ubus/ubus_common.h talloc.h "$I/"
	cp json-c/*.h "$I/json-c/"
	sed -e 's/@JSON_H_JSON_POINTER@/#include "json_pointer.h"/' \
		-e 's/@JSON_H_JSON_PATCH@/#include "json_patch.h"/' \
		json-c/json.h.cmakein > "$I/json-c/json.h"
	printf '#ifndef JSON_CONFIG_H\n#define JSON_CONFIG_H\n#define JSON_C_HAVE_INTTYPES_H 1\n#endif\n' \
		> "$I/json-c/json_config.h"
	cd "$TOP"
fi

# the router's libraries, once, and their link stubs
for f in $ROUTER_LIBS; do
	b=$Z/router-lib/$(basename "$f")
	[ -s "$b" ] || $SSH "$ROUTER" "cat $f" > "$b"
	scripts/zig-stub-so.sh "$b" "$Z/sysroot/lib" > /dev/null
done
cd "$Z/sysroot/lib"
for so in libubox.so.20260213 libubus.so.20251202 libblobmsg_json.so.20260213 \
	libjson-c.so.5 libtalloc.so.2; do
	ln -sf "$so" "${so%%.so*}.so"
done
cd "$TOP"

cmake -S . -B "$BUILD" -DBUILD_UQMID=ON \
	-DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
	-DCMAKE_C_COMPILER="$Z/bin/zcc" -DCMAKE_AR="$Z/bin/zar" -DCMAKE_RANLIB="$Z/bin/zranlib" \
	-DCMAKE_FIND_ROOT_PATH="$Z/sysroot" -DCMAKE_PREFIX_PATH=/ \
	-DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY \
	-DCMAKE_FIND_ROOT_PATH_MODE_PROGRAM=NEVER -DCMAKE_BUILD_TYPE=Release > /dev/null
cmake --build "$BUILD" -j"$(sysctl -n hw.ncpu 2>/dev/null || nproc)" --target uqmid uqmi

mkdir -p "$BUILD/out"
"$LLVM_BIN/llvm-strip" --strip-all -o "$BUILD/out/uqmid" "$BUILD/uqmid/uqmid"
"$LLVM_BIN/llvm-strip" --strip-all -o "$BUILD/out/uqmi" "$BUILD/uqmi/uqmi"
ls -l "$BUILD/out"
