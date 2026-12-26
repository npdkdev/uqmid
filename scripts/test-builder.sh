#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
#
# test-builder.sh: run the test suite on a Linux machine over ssh (BUILDER,
# default root@opi), for a development machine that cannot run it (macOS).
#
#   scripts/test-builder.sh                    the whole suite
#   scripts/test-builder.sh test_events        python3 -m unittest arguments
#
# Run it on the development machine. Needs here: curl, gh (GitHub CLI), tar,
# ssh. Needs on the builder: gcc, cmake, make, perl, pkg-config, python3,
# dpkg-deb and apt's package index. Nothing is installed there and the
# builder needs no internet: Debian's json-c and talloc packages are fetched
# here, checked there against apt's index and unpacked into BUILDER_DIR;
# libubox and ubus are built from source at the revisions of
# scripts/build-deps.sh.
#
# The files sent are the work tree's (tracked and new), so a change is tested
# before it is committed. No test may be skipped (UQMID_REQUIRE_ALL=1): the
# reference uqmi of the golden tests is built there too.
set -eu

cd "$(dirname "$0")/.."
TOP=$PWD
D=$TOP/.deps/test
BUILDER=${BUILDER:-root@opi}
BUILDER_DIR=${BUILDER_DIR:-/var/tmp/uqmid-test}
SSH=${SSH:-ssh -o ConnectTimeout=8 -o BatchMode=yes}
TESTS=${*:-discover}

# the revisions of scripts/build-deps.sh
LIBUBOX_REV=${LIBUBOX_REV:-$(sed -n 's/^LIBUBOX_REV=\${LIBUBOX_REV:-\(.*\)}$/\1/p' scripts/build-deps.sh)}
UBUS_REV=${UBUS_REV:-$(sed -n 's/^UBUS_REV=\${UBUS_REV:-\(.*\)}$/\1/p' scripts/build-deps.sh)}
[ -n "$LIBUBOX_REV" ] && [ -n "$UBUS_REV" ] || { echo "no revisions in scripts/build-deps.sh" >&2; exit 1; }
DEBS="libjson-c5 libjson-c-dev libtalloc2 libtalloc-dev"

mkdir -p "$D/src" "$D/deb"

# sources, once
for r in "libubox $LIBUBOX_REV" "ubus $UBUS_REV"; do
	set -- $r
	[ -s "$D/src/$1-$2.tgz" ] || gh api "repos/openwrt/$1/tarball/$2" > "$D/src/$1-$2.tgz"
done

# Debian's packages, once: the builder's index says where they are and what
# their checksums are ('url' name size SHA256:sum)
$SSH "$BUILDER" "apt-get download --print-uris $DEBS" > "$D/deb.list"
while read -r url name size sum; do
	url=${url#\'}
	url=${url%\'}
	[ -s "$D/deb/$name" ] || curl -sSfL -o "$D/deb/$name" "$url"
done < "$D/deb.list"

$SSH "$BUILDER" "rm -rf '$BUILDER_DIR/in' '$BUILDER_DIR/src.new' && mkdir -p '$BUILDER_DIR/in' '$BUILDER_DIR/src.new' '$BUILDER_DIR/src'"
# -m on the builder: its clock may be behind
COPYFILE_DISABLE=1 tar --no-xattrs -C "$D" -cf - src deb deb.list |
	$SSH "$BUILDER" "tar -xmf - -C '$BUILDER_DIR/in'"
git ls-files -z --cached --others --exclude-standard | COPYFILE_DISABLE=1 tar --no-xattrs --null -T - -cf - |
	$SSH "$BUILDER" "tar -xmf - -C '$BUILDER_DIR/src.new'"

$SSH "$BUILDER" "W='$BUILDER_DIR' LIBUBOX_REV='$LIBUBOX_REV' UBUS_REV='$UBUS_REV' TESTS='$TESTS' sh -s" <<'E'
set -eu
R=$W/root
P=$W/prefix
A=$(gcc -print-multiarch)
LIBDIR=$R/usr/lib/$A

# the dependencies, when they are not the ones built before
stamp="$LIBUBOX_REV $UBUS_REV $(cksum < "$W/in/deb.list")"
if [ "$(cat "$W/deps.stamp" 2> /dev/null)" != "$stamp" ]; then
	rm -rf "$R" "$P" "$W/deps" "$W/build"
	mkdir -p "$R" "$P" "$W/deps/libubox" "$W/deps/ubus"
	while read -r url name size sum; do
		got=$(sha256sum "$W/in/deb/$name" | cut -d' ' -f1)
		[ "SHA256:$got" = "$sum" ] || { echo "$name: not the package of apt's index" >&2; exit 1; }
		dpkg-deb -x "$W/in/deb/$name" "$R"
	done < "$W/in/deb.list"
	tar -xzmf "$W/in/src/libubox-$LIBUBOX_REV.tgz" -C "$W/deps/libubox" --strip-components 1
	tar -xzmf "$W/in/src/ubus-$UBUS_REV.tgz" -C "$W/deps/ubus" --strip-components 1

	export PKG_CONFIG_PATH="$LIBDIR/pkgconfig" PKG_CONFIG_SYSROOT_DIR="$R"
	for d in libubox ubus; do
		cmake -S "$W/deps/$d" -B "$W/deps/$d/build" \
			-DCMAKE_INSTALL_PREFIX="$P" -DCMAKE_PREFIX_PATH="$P;$R/usr" \
			-DCMAKE_LIBRARY_PATH="$LIBDIR" -DCMAKE_INCLUDE_PATH="$R/usr/include" \
			-DCMAKE_BUILD_TYPE=Release -DBUILD_LUA=OFF -DBUILD_EXAMPLES=OFF -DABIVERSION= \
			-DCMAKE_C_FLAGS="-I$P/include -I$R/usr/include" \
			-DCMAKE_EXE_LINKER_FLAGS="-L$P/lib -L$LIBDIR -Wl,-rpath,$P/lib:$LIBDIR" \
			-DCMAKE_SHARED_LINKER_FLAGS="-L$P/lib -L$LIBDIR" > /dev/null
		cmake --build "$W/deps/$d/build" -j"$(nproc)" > /dev/null
		cmake --install "$W/deps/$d/build" > /dev/null
	done
	echo "$stamp" > "$W/deps.stamp"
fi

# only the files that changed, so that make rebuilds only what it must
cd "$W/src.new"
find . -type f | while read -r f; do
	cmp -s "$f" "$W/src/$f" && continue
	mkdir -p "$W/src/$(dirname "$f")"
	cp "$f" "$W/src/$f"
done
cd "$W/src"
find . -type f | while read -r f; do
	[ -e "$W/src.new/$f" ] || rm -f "$f"
done
rm -rf "$W/src.new"

cd "$W"
[ -f build/CMakeCache.txt ] || cmake -S src -B build -DBUILD_UQMID=ON \
	-DCMAKE_PREFIX_PATH="$P;$R/usr" -DCMAKE_LIBRARY_PATH="$LIBDIR" \
	-DCMAKE_INCLUDE_PATH="$R/usr/include" -DCMAKE_C_FLAGS="-I$R/usr/include" > /dev/null
cmake --build build -j"$(nproc)" > build.log 2>&1 || { tail -n 40 build.log >&2; exit 1; }

# upstream uqmi for the golden tests (tests/build-reference.sh), once
if [ ! -x build/ref/uqmi/uqmi ]; then
	cmake -S src/tests/reference/uqmi-7914da4 -B build/ref \
		-DCMAKE_PREFIX_PATH="$P;$R/usr" -DCMAKE_LIBRARY_PATH="$LIBDIR" \
		-DCMAKE_INCLUDE_PATH="$R/usr/include" \
		-DCMAKE_C_FLAGS="-I$P/include -I$R/usr/include" \
		-DCMAKE_EXE_LINKER_FLAGS="-L$P/lib -L$LIBDIR -Wl,-rpath,$P/lib:$LIBDIR" > /dev/null
	cmake --build build/ref --target uqmi -j"$(nproc)" > ref.log 2>&1 || { tail -n 40 ref.log >&2; exit 1; }
fi

cd "$W/src/tests"
export UQMID_BUILD="$W/build" UQMID_DEPS="$P" LD_LIBRARY_PATH="$P/lib:$LIBDIR" UQMID_REQUIRE_ALL=1
# shellcheck disable=SC2086
python3 -m unittest $TESTS
E
