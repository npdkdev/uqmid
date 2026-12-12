#!/bin/sh
# zig-stub-so.sh <lib.so> <out dir>: a link-time stand-in for a router's
# shared library. OpenWrt strips its .so files to the program headers, which
# ld.lld cannot link against; the stub has the same SONAME and the same
# global symbols (functions empty, data objects of the same size), so a
# binary linked against it loads the router's real library at run time.
set -eu
in=$1; out=$2
RE=${LLVM_READELF:-llvm-readelf}
soname=$("$RE" -d "$in" | sed -n 's/.*(SONAME).*\[\(.*\)\]/\1/p')
[ -n "$soname" ] || { echo "no SONAME in $in" >&2; exit 1; }
c="$out/$soname.stub.c"
"$RE" --dyn-syms "$in" 2>/dev/null | awk '
	$5 == "GLOBAL" || $5 == "WEAK" {
		if ($7 == "UND" || $8 == "") next
		# musl loads by name: drop symbol versions (json-c has them)
		name = $8; sub(/@.*/, "", name)
		if (name !~ /^[A-Za-z_][A-Za-z0-9_]*$/ || seen[name]++) next
		if ($4 == "FUNC") printf "void %s(void) {}\n", name
		else if ($4 == "OBJECT") printf "char %s[%d] __attribute__((aligned(16)));\n", name, ($3 > 0 ? $3 : 1)
	}' > "$c"
zig cc -target aarch64-linux-musl -shared -nostdlib -Wl,-soname,"$soname" -o "$out/$soname" "$c"
rm -f "$c"
echo "$soname: $("$RE" --dyn-syms "$out/$soname" 2>/dev/null | grep -c GLOBAL) symbols"
