#!/bin/bash
# 汇总 shellcheck warning 级发现（按 code 计数 + 按文件）
cd /mnt/c/temp/v353build/src || exit 3
shellcheck -S warning -f gcc \
    check_gre_loop net cross-cloud-gw tunnel bird utils ha status cleanup \
    install-bird cross-cloud-gw-ha-switch > /tmp/sc_all.txt 2>&1
echo "=== total findings: $(grep -c 'SC[0-9]' /tmp/sc_all.txt)"
echo "=== by code"
grep -o 'SC[0-9]*' /tmp/sc_all.txt | sort | uniq -c | sort -rn
echo "=== by file"
awk -F: '/SC[0-9]/{print $1}' /tmp/sc_all.txt | sort | uniq -c | sort -rn
echo "=== 改动文件（net / check_gre_loop / cross-cloud-gw）的具体条目"
grep -E '^(net|check_gre_loop|cross-cloud-gw):' /tmp/sc_all.txt | head -20
