#!/bin/sh
# Refresh the upstream uqmi copy used as golden reference.
# usage: tests/reference/update.sh [commit]   (default 7914da4)
set -e
commit=${1:-7914da4}
top=$(git rev-parse --show-toplevel)
dst="$top/tests/reference/uqmi-$commit"
rm -rf "$dst"
mkdir -p "$dst"
services="ctl dms nas pds wds wms wda uim"
files="CMakeLists.txt qmi-errors.h common uqmi data/gen-code.pl data/gen-common.pm data/gen-error-list.pl data/gen-header.pl data/lib"
for s in $services; do files="$files data/qmi-service-$s.json"; done
git -C "$top" archive "$commit" $files | tar -x -C "$dst"
echo "copied upstream $commit to $dst"
