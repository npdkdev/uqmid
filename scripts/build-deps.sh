#!/bin/sh
# Build libubox and ubus from source into a local prefix so uqmid can be
# built on hosts that do not package them (CI, developer machines).
#
# Usage: scripts/build-deps.sh [PREFIX]
#   PREFIX defaults to $PWD/.deps/install
#
# Environment:
#   LIBUBOX_URL, LIBUBOX_REV, UBUS_URL, UBUS_REV  override sources/revisions
#
# Host packages needed: cmake, a C compiler, pkg-config, libjson-c-dev,
# libtalloc-dev (talloc is used by uqmid itself, not by these libraries).
set -eu

PREFIX=${1:-$PWD/.deps/install}
SRC=${DEPS_SRC:-$PWD/.deps/src}

# OpenWrt's official GitHub mirrors of git.openwrt.org/project/{libubox,ubus}.
LIBUBOX_URL=${LIBUBOX_URL:-https://github.com/openwrt/libubox}
LIBUBOX_REV=${LIBUBOX_REV:-859f7dc923ed3bc9c4f33f8acbd4487fcf1d0bf7}
UBUS_URL=${UBUS_URL:-https://github.com/openwrt/ubus}
UBUS_REV=${UBUS_REV:-faa929a7e720815e972768ce1bb04c4e572a1332}

fetch() {
	url=$1 rev=$2 dir=$3
	if [ ! -d "$dir/.git" ]; then
		git init -q "$dir"
		git -C "$dir" remote add origin "$url"
	fi
	git -C "$dir" fetch -q --depth 1 origin "$rev"
	git -C "$dir" checkout -q FETCH_HEAD
}

build() {
	dir=$1; shift
	cmake -S "$dir" -B "$dir/build" \
		-DCMAKE_INSTALL_PREFIX="$PREFIX" \
		-DCMAKE_PREFIX_PATH="$PREFIX" \
		-DCMAKE_BUILD_TYPE=Release \
		"$@" >/dev/null
	cmake --build "$dir/build" -j"$(nproc 2>/dev/null || echo 2)" >/dev/null
	cmake --install "$dir/build" >/dev/null
}

mkdir -p "$SRC" "$PREFIX"

fetch "$LIBUBOX_URL" "$LIBUBOX_REV" "$SRC/libubox"
build "$SRC/libubox" -DBUILD_LUA=OFF -DBUILD_EXAMPLES=OFF -DABIVERSION=

fetch "$UBUS_URL" "$UBUS_REV" "$SRC/ubus"
build "$SRC/ubus" -DBUILD_LUA=OFF -DBUILD_EXAMPLES=OFF \
	-DCMAKE_C_FLAGS="-I$PREFIX/include" \
	-DCMAKE_EXE_LINKER_FLAGS="-L$PREFIX/lib -Wl,-rpath,$PREFIX/lib" \
	-DCMAKE_SHARED_LINKER_FLAGS="-L$PREFIX/lib"

echo "deps installed in $PREFIX"
