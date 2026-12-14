#!/bin/bash
# shellcheck 门禁：-S error 必须零输出；同时统计 warning 与改动文件的 SC2086/SC2046
cd /mnt/c/temp/v353build/src || exit 3
shellcheck --version | sed -n '2p'
echo "=== shellcheck -S error"
shellcheck -S error -f gcc \
    check_gre_loop net cross-cloud-gw tunnel bird utils ha status cleanup \
    install-bird cross-cloud-gw-ha-switch
echo "rc_error=$?"
echo "=== shellcheck -S warning（条数）"
shellcheck -S warning -f gcc \
    check_gre_loop net cross-cloud-gw tunnel bird utils ha status cleanup \
    install-bird cross-cloud-gw-ha-switch 2>&1 | wc -l
echo "=== 改动文件中的 SC2086 / SC2046"
shellcheck -S info -f gcc net check_gre_loop cross-cloud-gw 2>&1 | grep -E 'SC2086|SC2046' || echo "  none"
