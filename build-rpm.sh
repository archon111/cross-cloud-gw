#!/bin/bash
# 在 Kylin V10 / EL9 上构建 3.4.0-15 的二进制包与源码包
# 前置: rpm-build, rpmdevtools, systemd-rpm-macros（Kylin 自带）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/rpms"
TOP="$(mktemp -d)"
trap 'rm -rf "$TOP"' EXIT

mkdir -p "$TOP"/{BUILD,RPMS,SOURCES,SPECS,SRPMS,BUILDROOT}

rpmbuild -ba \
    --define "_topdir $TOP" \
    --define "_sourcedir $HERE/src" \
    --define "_specdir $HERE" \
    --define "_buildrootdir $TOP/BUILDROOT" \
    "$HERE/cross-cloud-gw.spec"

mkdir -p "$OUT"
cp -v "$TOP"/RPMS/noarch/*.rpm "$TOP"/SRPMS/*.rpm "$OUT"/

echo
echo "产物:"
ls -l "$OUT"
echo
echo "提示: 若在非 Kylin 发行版上构建，%{_unitdir} 可能未定义，追加："
echo "      --define \"_unitdir /usr/lib/systemd/system\""
