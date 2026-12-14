#!/bin/bash
# 用独立 shellcheck 二进制做静态检查（绕开 pacman 锁）
set -u
SC=/tmp/shellcheck
if [ ! -x "$SC" ]; then
    cd /tmp || exit 1
    curl -fsSL -o sc.tar.xz \
      https://github.com/koalaman/shellcheck/releases/download/v0.10.0/shellcheck-v0.10.0.linux.x86_64.tar.xz \
    || curl -fsSL -o sc.tar.xz \
      https://shellcheck.storage.googleapis.com/shellcheck-v0.10.0.linux.x86_64.tar.xz \
    || { echo "DOWNLOAD FAILED"; exit 2; }
    tar -xJf sc.tar.xz || { echo "EXTRACT FAILED"; exit 3; }
    cp shellcheck-v0.10.0/shellcheck "$SC" && chmod +x "$SC"
fi
"$SC" --version | sed -n '2p'
cd /mnt/c/temp/v353build/src || exit 1
FILES="check_gre_loop net cross-cloud-gw tunnel bird utils ha status cleanup install-bird cross-cloud-gw-ha-switch"
echo "=== shellcheck -S error"
"$SC" -S error $FILES
echo "rc_error=$?"
echo "=== shellcheck -S warning（条数）"
"$SC" -S warning $FILES 2>&1 | grep -c '^In ' || true
echo "=== 本次改动文件里的 SC2086 / SC1090"
"$SC" -S info net check_gre_loop cross-cloud-gw 2>&1 | grep -E 'SC2086|SC1090|SC1091' | head -10
echo "=== 完成"
