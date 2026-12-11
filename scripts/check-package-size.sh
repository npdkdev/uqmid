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
# What gets loaded: the sum of the ELF load segments. On aarch64 the
# linker aligns the writable segment to 64 KB pages, so the file size can
# jump by up to 64 KB of zeros when the code crosses a page; the loaded
# size does not (docs/status.md).
loaded=$(python3 - "$tmp/$file" <<'PY'
import struct, sys
d = open(sys.argv[1], "rb").read()
if d[:4] != b"\x7fELF":
    print("-"); sys.exit()
is64, end = d[4] == 2, "<" if d[5] == 1 else ">"
if is64:
    phoff, = struct.unpack_from(end + "Q", d, 0x20)
    phentsize, phnum = struct.unpack_from(end + "HH", d, 0x36)
else:
    phoff, = struct.unpack_from(end + "I", d, 0x1c)
    phentsize, phnum = struct.unpack_from(end + "HH", d, 0x2a)
total = 0
for i in range(phnum):
    o = phoff + i * phentsize
    if struct.unpack_from(end + "I", d, o)[0] != 1:
        continue
    total += struct.unpack_from(end + ("Q" if is64 else "I"), d, o + (0x20 if is64 else 0x10))[0]
print(total)
PY
)
echo "$ipk: /$file is $size bytes, $loaded loaded (budget $max)"
[ "$size" -le "$max" ]
