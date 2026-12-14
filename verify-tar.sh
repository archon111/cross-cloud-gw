#!/bin/bash
# 从 tar 包解出的源码树重新构建并逐文件校验（在 WSL 中运行）
R=/tmp/rbt/RPMS/noarch/cross-cloud-gw-3.5.0-2.noarch.rpm
S=/tmp/rbt/SRPMS/cross-cloud-gw-3.5.0-2.src.rpm
SRC=/mnt/c/temp/tarcheck/build/src
rm -rf /tmp/rbt && mkdir -p /tmp/rbt/{BUILD,RPMS,SOURCES,SPECS,SRPMS,BUILDROOT}
rpmbuild -ba --define "_topdir /tmp/rbt" --define "_buildrootdir /tmp/rbt/BUILDROOT" \
  --define "_unitdir /usr/lib/systemd/system" \
  --define "_sourcedir $SRC" --define "_specdir /mnt/c/temp/tarcheck/build" \
  /mnt/c/temp/tarcheck/build/cross-cloud-gw.spec > /tmp/rbt.log 2>&1
echo "rpmbuild rc=$?"
ls -l "$R" "$S" 2>/dev/null || { tail -15 /tmp/rbt.log; exit 1; }
echo "--- qip"
rpm -qip "$R" | sed -n '1,3p'
rm -rf /tmp/xt && mkdir -p /tmp/xt
rpm2cpio "$R" | cpio -idm --quiet -D /tmp/xt
echo "--- payload diff"
for f in check_gre_loop net cross-cloud-gw tunnel bird utils status cleanup ha; do
  for d in lib bin; do
    s=/tmp/xt/opt/cross-cloud-gw/$d/$f
    [ -f "$s" ] || continue
    if diff -q "$s" "$SRC/$f" >/dev/null; then echo "  OK $d/$f"; else echo "  MISMATCH $d/$f"; fi
  done
done
for f in config.conf keepalived.template bird.conf.template; do
  if diff -q "/tmp/xt/etc/cross-cloud-gw/$f" "$SRC/$f" >/dev/null; then echo "  OK etc/$f"; else echo "  MISMATCH etc/$f"; fi
done
if diff -q "/tmp/xt/etc/systemd/system/keepalived.service.d/10-after-check-gre.conf" \
           "$SRC/keepalived-after-check-gre.conf" >/dev/null; then echo "  OK drop-in"; else echo "  MISMATCH drop-in"; fi
echo -n "srpm members: "; rpm2cpio "$S" | cpio -t --quiet | wc -l
