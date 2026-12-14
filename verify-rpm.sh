#!/bin/bash
# 在 WSL(archlinux) 里校验 rpmbuild 产物（3.5.0-3）
R=/tmp/rb353/RPMS/noarch/cross-cloud-gw-3.5.0-3.noarch.rpm
S=/tmp/rb353/SRPMS/cross-cloud-gw-3.5.0-3.src.rpm
SRC=/mnt/c/temp/v353build/src
ls -l "$R" "$S" || exit 1
echo "=== rpm -qip"
rpm -qip "$R" | sed -n '1,3p'
echo "=== config 标记"
rpm -qcp "$R"
echo "=== drop-in"
rpm -qlp "$R" | grep -E 'keepalived.service.d'
echo "=== %post 关键行"
rpm -qp --scripts "$R" | grep -nE 'restart check-gre|reset-failed|HA_ROLE="BACKUP"' | head -5
echo "=== 解包比对"
rm -rf /tmp/x353; mkdir -p /tmp/x353
rpm2cpio "$R" | cpio -idm --quiet -D /tmp/x353
for f in check_gre_loop net cross-cloud-gw tunnel bird utils ha status cleanup; do
  for d in lib bin; do
    s=/tmp/x353/opt/cross-cloud-gw/$d/$f
    [ -f "$s" ] || continue
    if diff -q "$s" "$SRC/$f" >/dev/null; then echo "  OK $d/$f"; else echo "  MISMATCH $d/$f"; fi
  done
done
for f in config.conf keepalived.template bird.conf.template; do
  if diff -q "/tmp/x353/etc/cross-cloud-gw/$f" "$SRC/$f" >/dev/null; then echo "  OK etc/$f"; else echo "  MISMATCH etc/$f"; fi
done
echo -n "srpm members: "; rpm2cpio "$S" | cpio -t --quiet | wc -l
