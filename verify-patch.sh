#!/bin/bash
# 校验 3.5.0-2 -> 3.5.0-3 补丁：GNU patch -p1 应用后必须与 3.5.0-3 src 完全一致
set -u
P=/mnt/c/temp/pp2
W=/tmp/pv353
rm -rf "$W"; mkdir -p "$W"
cp -r "$P/old" "$W/root"
( cd "$W/root" && patch -p1 --dry-run < "$P/out.patch" >/tmp/dry353.log 2>&1 ) \
    && echo "dry-run OK" || { echo "DRY-RUN FAILED"; head -10 /tmp/dry353.log; exit 1; }
( cd "$W/root" && patch -p1 --silent < "$P/out.patch" ) || { echo "APPLY FAILED"; exit 1; }
if diff -ruN "$W/root/src" "$P/new/src" > /tmp/pd353.txt; then
    echo "APPLIED: 结果与 3.5.0-3 src 完全一致"
else
    echo "APPLIED 但存在差异："; head -12 /tmp/pd353.txt
fi
