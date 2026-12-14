#!/bin/bash
# 最终 shellcheck 记录（result 输出即交付证据）
cd /mnt/c/temp/v353build/src || exit 3
FILES="check_gre_loop net cross-cloud-gw tunnel bird utils ha status cleanup install-bird cross-cloud-gw-ha-switch"
shellcheck --version | sed -n '2p'

shellcheck -S error -f gcc $FILES > /tmp/sc_err.txt 2>&1
rc_err=$?
echo "error_level_lines=$(wc -l < /tmp/sc_err.txt)"
echo "error_level_rc=$rc_err"
if [ -s /tmp/sc_err.txt ]; then echo "--- error 内容 ---"; cat /tmp/sc_err.txt; fi

shellcheck -S warning -f gcc $FILES > /tmp/sc_warn.txt 2>&1
echo "warning_total=$(grep -c 'SC[0-9][0-9][0-9][0-9]' /tmp/sc_warn.txt)"
echo "--- by code ---"
grep -o 'SC[0-9][0-9][0-9][0-9]' /tmp/sc_warn.txt | sort | uniq -c | sort -rn
echo "--- 改动文件是否含 SC2086/SC2046 ---"
if grep -E '^(net|check_gre_loop|cross-cloud-gw):' /tmp/sc_warn.txt | grep -qE 'SC2086|SC2046'; then
    grep -E '^(net|check_gre_loop|cross-cloud-gw):' /tmp/sc_warn.txt | grep -E 'SC2086|SC2046'
else
    echo "  none"
fi
