#!/bin/sh
# Build upstream uqmi (tests/reference) for the golden tests.
# usage: tests/build-reference.sh [BUILD_DIR] [DEPS_PREFIX]
# BUILD_DIR defaults to build/ref, DEPS_PREFIX to .deps/install if it exists.
# The binary ends up in BUILD_DIR/uqmi/uqmi. It is never installed.
set -e
top=$(cd "$(dirname "$0")/.." && pwd)
src="$top/tests/reference/uqmi-7914da4"
out=${1:-$top/build/ref}
deps=${2:-$top/.deps/install}

set --
if [ -d "$deps" ]; then
	set -- -DCMAKE_PREFIX_PATH="$deps" \
		-DCMAKE_C_FLAGS="-I$deps/include" \
		-DCMAKE_EXE_LINKER_FLAGS="-L$deps/lib -Wl,-rpath,$deps/lib"
fi
cmake -S "$src" -B "$out" "$@" >/dev/null
cmake --build "$out" --target uqmi -j"$(nproc 2>/dev/null || echo 2)" >/dev/null
echo "$out/uqmi/uqmi"
