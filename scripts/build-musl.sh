#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# build-musl.sh: build uqmid and uqmi for an aarch64 musl router (ImmortalWrt
# 25.12.2 rockchip/armv8) without the OpenWrt SDK, which only runs on
# x86_64: on a Linux aarch64 machine (BUILDER, over ssh) with its own gcc
# and Debian's musl packages. Gives bare stripped binaries in
# build/musl/out, not packages: for a quick test on the router (copy them
# over an installed release); releases still come from scripts/build-sdk.sh.
#
# Run it on the development machine. Needs here: curl, gh (GitHub CLI), tar,
# ssh, and the router's libraries, read over ssh from ROUTER (default
# root@192.168.1.1) once and kept in .deps/musl/router-lib. Needs on the
# builder: gcc, binutils, the kernel headers (linux-libc-dev), cmake, make,
# perl, dpkg-deb and apt's package index (apt-cache) for Debian's checksums.
# Nothing is installed there: the musl packages are unpacked into
# BUILDER_DIR, and the builder needs no internet.
#
# The headers come from the sources of the versions on the router (set
# below). OpenWrt strips its .so files to the program headers, which ld
# cannot link against, so the builder makes link stubs with the same SONAMEs
# and symbols; the binary loads the router's real libraries at run time.
set -eu

cd "$(dirname "$0")/.."
TOP=$PWD
M=$TOP/.deps/musl
OUT=$TOP/build/musl/out
ROUTER=${ROUTER:-root@192.168.1.1}
BUILDER=${BUILDER:-root@opi}
BUILDER_DIR=${BUILDER_DIR:-/var/tmp/uqmid-build}
SSH=${SSH:-ssh -o ConnectTimeout=8 -o BatchMode=yes}

# what the router has (apk info -v): libubox20260213-2026.06.19~7dd12784,
# libubus20251202-2026.06.28~24864e78, libjson-c5-0.18, libtalloc-2.4.2
LIBUBOX_REV=${LIBUBOX_REV:-7dd12784}
UBUS_REV=${UBUS_REV:-24864e78}
JSONC_TAG=${JSONC_TAG:-json-c-0.18-20240915}
TALLOC_TAG=${TALLOC_TAG:-talloc-2.4.2}
ROUTER_LIBS="/lib/libubox.so.20260213 /lib/libubus.so.20251202
/lib/libblobmsg_json.so.20260213 /usr/lib/libjson-c.so.5.4.0
/usr/lib/libtalloc.so.2"
# Debian trixie's musl, the version of the builder's package index
MUSL_DEB=${MUSL_DEB:-1.2.5-3.1~deb13u1}
MUSL_POOL=${MUSL_POOL:-https://deb.debian.org/debian/pool/main/m/musl}

mkdir -p "$M/src" "$M/router-lib" "$M/deb" "$M/include/libubox" "$M/include/json-c" "$OUT"

# headers, once
I=$M/include
if [ ! -f "$I/libubus.h" ]; then
	cd "$M/src"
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

# the router's libraries, once
for f in $ROUTER_LIBS; do
	b=$M/router-lib/$(basename "$f")
	[ -s "$b" ] || $SSH "$ROUTER" "cat $f" > "$b"
done

# Debian's musl packages, once; the builder checks them against its index
for p in musl musl-dev musl-tools; do
	d=$M/deb/${p}_${MUSL_DEB}_arm64.deb
	[ -s "$d" ] || curl -sSfL -o "$d" "$MUSL_POOL/${p}_${MUSL_DEB}_arm64.deb"
done

# the tracked files as they are in the work tree, the headers, the
# libraries and the packages; -m on the builder: its clock may be behind
$SSH "$BUILDER" "rm -rf '$BUILDER_DIR/src' '$BUILDER_DIR/in' && mkdir -p '$BUILDER_DIR/src' '$BUILDER_DIR/in'"
git ls-files -z | COPYFILE_DISABLE=1 tar --no-xattrs --null -T - -cf - |
	$SSH "$BUILDER" "tar -xmf - -C '$BUILDER_DIR/src'"
COPYFILE_DISABLE=1 tar --no-xattrs -C "$M" -cf - include router-lib deb |
	$SSH "$BUILDER" "tar -xmf - -C '$BUILDER_DIR/in'"

$SSH "$BUILDER" "W='$BUILDER_DIR' MUSL_DEB='$MUSL_DEB' sh -s" <<'E'
set -eu
T=aarch64-linux-musl
R=$W/musl
rm -rf "$R" "$W/sysroot" "$W/bin" "$W/build"
mkdir -p "$R" "$W/sysroot/lib" "$W/bin"

for p in musl musl-dev musl-tools; do
	d=$W/in/deb/${p}_${MUSL_DEB}_arm64.deb
	want=$(apt-cache show "$p=$MUSL_DEB" | awk '/^SHA256:/ { print $2; exit }')
	got=$(sha256sum "$d" | cut -d' ' -f1)
	[ -n "$want" ] && [ "$want" = "$got" ] || { echo "$p: not the package of apt's index" >&2; exit 1; }
	dpkg-deb -x "$d" "$R"
done
sed -e "s#/usr/include/$T#$R/usr/include/$T#g" -e "s#/usr/lib/$T#$R/usr/lib/$T#g" \
	"$R/usr/lib/$T/musl-gcc.specs" > "$W/musl-gcc.specs"

# the kernel's headers (linux-libc-dev), without glibc's next to them
mkdir -p "$W/sysroot/kernel"
ln -s /usr/include/linux /usr/include/asm-generic "$W/sysroot/kernel/"
ln -s "/usr/include/$(gcc -print-multiarch)/asm" "$W/sysroot/kernel/asm"

# PIE as OpenWrt builds it: shared library data goes through the GOT, no copy
# relocations against the link stubs
printf '#!/bin/sh\nexec gcc "$@" -specs %s -idirafter %s -fPIE -pie\n' "$W/musl-gcc.specs" "$W/sysroot/kernel" \
	> "$W/bin/mcc"
chmod +x "$W/bin/mcc"

# link stubs: the SONAME and the global symbols of each library (functions
# empty, data objects of the same size)
cd "$W/sysroot/lib"
for lib in "$W"/in/router-lib/*; do
	soname=$(readelf -d "$lib" | sed -n 's/.*(SONAME).*\[\(.*\)\]/\1/p')
	[ -n "$soname" ] || { echo "no SONAME in $lib" >&2; exit 1; }
	readelf -W -D -s "$lib" 2> /dev/null | awk '
		$5 == "GLOBAL" || $5 == "WEAK" {
			if ($7 == "UND" || $8 == "") next
			# musl loads by name: drop symbol versions (json-c has them)
			name = $8; sub(/@.*/, "", name)
			if (name !~ /^[A-Za-z_][A-Za-z0-9_]*$/ || seen[name]++) next
			if ($4 == "FUNC") printf "void %s(void) {}\n", name
			else if ($4 == "OBJECT") printf "char %s[%d] __attribute__((aligned(16)));\n", name, ($3 > 0 ? $3 : 1)
		}' > stub.c
	[ -s stub.c ] || { echo "no symbols read from $lib" >&2; exit 1; }
	gcc -shared -nostdlib -Wl,-soname,"$soname" -o "$soname" stub.c
	rm -f stub.c
	ln -sf "$soname" "${soname%%.so*}.so"
done
cp -R "$W/in/include" "$W/sysroot/include"

cd "$W"
cmake -S src -B build -DBUILD_UQMID=ON \
	-DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
	-DCMAKE_C_COMPILER="$W/bin/mcc" \
	-DCMAKE_FIND_ROOT_PATH="$W/sysroot" -DCMAKE_PREFIX_PATH=/ \
	-DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY \
	-DCMAKE_FIND_ROOT_PATH_MODE_PROGRAM=NEVER -DCMAKE_BUILD_TYPE=Release > /dev/null
cmake --build build -j"$(nproc)" --target uqmid uqmi

mkdir -p out
strip --strip-all -o out/uqmid build/uqmid/uqmid
strip --strip-all -o out/uqmi build/uqmi/uqmi
E

$SSH "$BUILDER" "tar -C '$BUILDER_DIR/out' -cf - uqmid uqmi" | tar -xmf - -C "$OUT"
ls -l "$OUT"
