%global optdir /opt/cross-cloud-gw
%global logdir /var/log/cross-cloud-gw
%global bindir /usr/local/bin

Name:           cross-cloud-gw
Version:        3.5.0
Release:        3%{?dist}
Summary:        Cross-cloud GRE tunnel with HA and optional BIRD+BFD
License:        MIT
URL:            https://example.com

Source0:        cross-cloud-gw
Source1:        install-bird
Source2:        check_gre_loop
Source3:        cross-cloud-gw-ha-switch
Source4:        utils
Source5:        tunnel
Source6:        net
Source7:        ha
Source8:        bird
Source9:        status
Source10:       config.conf
Source11:       ha.conf
Source12:       remote_ips.conf
Source13:       keepalived.template
Source14:       bird.conf.template
Source15:       logrotate.conf
Source16:       99-cross-cloud-gw.conf
Source17:       cross-cloud-gw-master.service
Source18:       cross-cloud-gw-backup.service
Source19:       check-gre.service
Source20:       cleanup
Source21:       keepalived-after-check-gre.conf
Source22:       ha-policy

BuildArch:      noarch
Requires:       iptables, iproute, kmod, procps-ng, systemd, keepalived, iputils, conntrack-tools, bird

%description
Cross-cloud GRE tunnel with HA and BIRD/BFD failover.
3.5.0: 4-tunnel full mesh, resident dataplane, BACKUP-only intra steering with
anti-loop guards (CROSS_CLOUD_FWD chain, pref 2000/2005), GRE input whitelist.

%install
install -d %{buildroot}%{optdir}/bin
install -d %{buildroot}%{optdir}/lib
install -d %{buildroot}%{_sysconfdir}/cross-cloud-gw
install -d %{buildroot}%{_sysconfdir}/logrotate.d
install -d %{buildroot}%{_sysconfdir}/sysctl.d
install -d %{buildroot}%{_unitdir}
install -d %{buildroot}%{_sysconfdir}/systemd/system/keepalived.service.d
install -d %{buildroot}%{logdir}
install -d %{buildroot}%{bindir}

install -m 0755 %{SOURCE0} %{buildroot}%{optdir}/bin/cross-cloud-gw
install -m 0755 %{SOURCE1} %{buildroot}%{optdir}/bin/install-bird
install -m 0755 %{SOURCE2} %{buildroot}%{optdir}/bin/check_gre_loop
install -m 0755 %{SOURCE3} %{buildroot}%{optdir}/bin/cross-cloud-gw-ha-switch

install -m 0755 %{SOURCE4} %{buildroot}%{optdir}/lib/utils
install -m 0755 %{SOURCE5} %{buildroot}%{optdir}/lib/tunnel
install -m 0755 %{SOURCE6} %{buildroot}%{optdir}/lib/net
install -m 0755 %{SOURCE7} %{buildroot}%{optdir}/lib/ha
install -m 0755 %{SOURCE8} %{buildroot}%{optdir}/lib/bird
install -m 0755 %{SOURCE9} %{buildroot}%{optdir}/lib/status
install -m 0755 %{SOURCE20} %{buildroot}%{optdir}/lib/cleanup
install -m 0755 %{SOURCE22} %{buildroot}%{optdir}/lib/ha-policy

ln -sf %{optdir}/bin/cross-cloud-gw %{buildroot}%{bindir}/cross-cloud-gw
ln -sf %{optdir}/bin/install-bird %{buildroot}%{bindir}/install-bird
ln -sf %{optdir}/bin/check_gre_loop %{buildroot}%{bindir}/check_gre_loop
ln -sf %{optdir}/bin/cross-cloud-gw-ha-switch %{buildroot}%{bindir}/cross-cloud-gw-ha-switch

install -m 0644 %{SOURCE10} %{buildroot}%{_sysconfdir}/cross-cloud-gw/config.conf
install -m 0644 %{SOURCE11} %{buildroot}%{_sysconfdir}/cross-cloud-gw/ha.conf
install -m 0644 %{SOURCE12} %{buildroot}%{_sysconfdir}/cross-cloud-gw/remote_ips.conf
install -m 0644 %{SOURCE13} %{buildroot}%{_sysconfdir}/cross-cloud-gw/keepalived.template
install -m 0644 %{SOURCE14} %{buildroot}%{_sysconfdir}/cross-cloud-gw/bird.conf.template
install -m 0644 %{SOURCE16} %{buildroot}%{_sysconfdir}/sysctl.d/99-cross-cloud-gw.conf

install -m 0644 %{SOURCE15} %{buildroot}%{_sysconfdir}/logrotate.d/cross-cloud-gw
install -m 0644 %{SOURCE17} %{buildroot}%{_unitdir}/cross-cloud-gw-master.service
install -m 0644 %{SOURCE18} %{buildroot}%{_unitdir}/cross-cloud-gw-backup.service
install -m 0644 %{SOURCE19} %{buildroot}%{_unitdir}/check-gre.service
install -m 0644 %{SOURCE21} %{buildroot}%{_sysconfdir}/systemd/system/keepalived.service.d/10-after-check-gre.conf

%files
%{optdir}/bin/cross-cloud-gw
%{optdir}/bin/install-bird
%{optdir}/bin/check_gre_loop
%{optdir}/bin/cross-cloud-gw-ha-switch
%{optdir}/lib/utils
%{optdir}/lib/tunnel
%{optdir}/lib/net
%{optdir}/lib/ha
%{optdir}/lib/bird
%{optdir}/lib/status
%{optdir}/lib/cleanup
%{optdir}/lib/ha-policy
%{bindir}/cross-cloud-gw
%{bindir}/install-bird
%{bindir}/check_gre_loop
%{bindir}/cross-cloud-gw-ha-switch
%config(noreplace) %{_sysconfdir}/cross-cloud-gw/config.conf
%config(noreplace) %{_sysconfdir}/cross-cloud-gw/ha.conf
%config(noreplace) %{_sysconfdir}/cross-cloud-gw/remote_ips.conf
%config(noreplace) %{_sysconfdir}/sysctl.d/99-cross-cloud-gw.conf
%config(noreplace) %{_sysconfdir}/logrotate.d/cross-cloud-gw
%{_sysconfdir}/cross-cloud-gw/keepalived.template
%{_sysconfdir}/cross-cloud-gw/bird.conf.template
%{_unitdir}/cross-cloud-gw-master.service
%{_unitdir}/cross-cloud-gw-backup.service
%{_unitdir}/check-gre.service
%dir %{_sysconfdir}/systemd/system/keepalived.service.d
%{_sysconfdir}/systemd/system/keepalived.service.d/10-after-check-gre.conf
%dir %attr(0755, root, root) %{logdir}

%post
mkdir -p %{logdir}
chown root:root %{logdir}
chmod 0755 %{logdir}

CFG=%{_sysconfdir}/cross-cloud-gw

# 1) 补齐 3.5.0 新增配置键（config.conf 为 %config(noreplace)，旧文件不会被覆盖）
if [ -f "$CFG/config.conf" ]; then
    ensure_key() { grep -q "^$1=" "$2" 2>/dev/null || echo "$1=$3" >> "$2"; }
    # BUSINESS_CIDR: business subnet scope for fallback/fence rules
    # (RFC 5737 placeholder here; set the real VPC subnet, e.g. 10.x.y.0/27)
    ensure_key BUSINESS_CIDR     "$CFG/config.conf" '"192.0.2.0/27"'
    ensure_key CEN_IF            "$CFG/config.conf" '"eth0"'
    ensure_key GARP_ROUNDS       "$CFG/config.conf" '"2"'
    ensure_key GARP_INTERVAL_MS  "$CFG/config.conf" '"5"'
    ensure_key HEALTH_STABLE_SEC "$CFG/config.conf" '"3"'
fi

# 2) HA 优先级迁移：旧默认 150 按角色改写（MASTER=200 / BACKUP=150），其它值保持不动
if [ -f "$CFG/ha.conf" ]; then
    role=$(awk -F'"' '/^HA_ROLE=/{print $2; exit}' "$CFG/ha.conf")
    cur=$(awk -F'"' '/^HA_PRIORITY=/{print $2; exit}' "$CFG/ha.conf")
    want=""
    case "$role" in
        MASTER) want=200 ;;
        BACKUP) want=150 ;;
    esac
    if [ -n "$want" ] && [ "$cur" != "$want" ]; then
        case "$cur" in
            ""|150)
                cp -a "$CFG/ha.conf" "$CFG/ha.conf.rpmsave.$(date +%%s)" 2>/dev/null || :
                sed -i "s/^HA_PRIORITY=.*/HA_PRIORITY=\"$want\"/" "$CFG/ha.conf"
                ;;
        esac
    fi
fi

# 3) 依赖顺序生效（check-gre.service 先于 keepalived）
systemctl daemon-reload >/dev/null 2>&1 || :

# 4) BIRD 按新模板重建配置（先恢复路由，再让新版守护进程开始判定）
if [ -x /opt/cross-cloud-gw/lib/bird ] && grep -q '^BIRD_ENABLED="yes"' "$CFG/config.conf" 2>/dev/null; then
    /opt/cross-cloud-gw/lib/bird setup >/dev/null 2>&1 || :
fi

# 5) 杀掉旧版 check_gre_loop 驻留进程（3.4.0-13 会按 metric==100 判死并 pkill bird）
#    放在 BIRD 重建之后：此时 table 100 已就绪，新版预热窗可覆盖后续步骤。
if systemctl is-active --quiet check-gre.service 2>/dev/null; then
    systemctl restart check-gre.service >/dev/null 2>&1 || :
elif systemctl is-failed --quiet check-gre.service 2>/dev/null; then
    systemctl reset-failed check-gre.service >/dev/null 2>&1 || :
    systemctl restart check-gre.service >/dev/null 2>&1 || :
fi

# 6) 重新生成 keepalived.conf（新权重/preempt_delay）并平滑重载
if [ -f "$CFG/ha.conf" ] && grep -q '^HA_PEER_MGMT_IP="..*"' "$CFG/ha.conf"; then
    if /opt/cross-cloud-gw/bin/cross-cloud-gw --setup-ha; then
        systemctl reload keepalived >/dev/null 2>&1 || systemctl try-restart keepalived >/dev/null 2>&1 || :
    else
        echo "WARNING: HA config failed validation; Keepalived was not reloaded" >&2
    fi
fi

# 7) 数据面按当前角色收敛；FAULT 态（两个单元都没起）的备机也要收敛；
#    放 /etc/cross-cloud-gw/no-autoapply 可关闭。绝不对非 MASTER 执行 --apply（会抢流量）。
if [ ! -f "$CFG/no-autoapply" ]; then
    if systemctl is-active --quiet cross-cloud-gw-master.service 2>/dev/null; then
        /opt/cross-cloud-gw/bin/cross-cloud-gw --apply >/dev/null 2>&1 || :
    elif systemctl is-active --quiet cross-cloud-gw-backup.service 2>/dev/null; then
        /opt/cross-cloud-gw/bin/cross-cloud-gw --standby >/dev/null 2>&1 || :
    elif grep -q '^HA_ROLE="BACKUP"' "$CFG/ha.conf" 2>/dev/null; then
        /opt/cross-cloud-gw/bin/cross-cloud-gw --standby >/dev/null 2>&1 || :
    fi
fi

sysctl --system >/dev/null 2>&1 || :

%preun
if [ $1 -eq 0 ]; then
    /opt/cross-cloud-gw/lib/cleanup >/dev/null 2>&1 || :
fi

%postun
systemctl daemon-reload >/dev/null 2>&1 || :
if [ $1 -eq 0 ]; then
    sysctl --system >/dev/null 2>&1 || :
    rm -rf /run/gre-health/
fi

%changelog
* Mon Dec  7 2026 Your Name <you@example.com> - 3.5.0-3
- Lint: shellcheck 0.12.0 全量清零（-S error 与 -S warning 均为 0 条）；
  清理未使用变量（改用 `_` 占位/export 共享常量）、裸重定向、未引用的命令替换、SC1090 动态 source。
- Fix: %post 在 BIRD 重建后重启 check-gre.service，杀掉旧版驻留进程；failed 态也恢复。
- Fix: %post 数据面收敛覆盖 FAULT 态备机（按 HA_ROLE=BACKUP 补执行 --standby）。
- Fix: check_gre_loop 的 ping 探测改为仅针对 BFD Down 的隧道，每轮最多 1 次（轮询下标），
       全部 BFD Down 时的降权时延从 ~9s 回到 ~4.5-6s。
- Fix: standby 的 intra 判定与 tunnel 对齐（PEER_INTRA_IP 可覆盖 HA_PEER_MGMT_IP）。
- Fix: standby/cleanup 用 ip neigh show proxy 枚举 + ip -force -batch 清空全部代理 ARP（含历史 VIP）。
- Fix: remove_gre_input_guard 扫描 INPUT 上所有 -p gre 规则清除（不再依赖旧配置列表）；
       install 时先补 DROP 再插 ACCEPT，消除中间无过滤窗口。
- Fix: cleanup 用 while 循环删除 FORWARD 跳转，避免 Too many links 导致 -X 失败。
- New: 冷启动保护——table 100 为空时推迟 GARP 并写 /run/gre-health/garp.pending，
       由 check_gre_loop 在 route_ok 成立后补发。
- New: net 增加 garp 子命令；cmd_apply 末尾统一调用，不再手写 arping 循环。
* Mon Dec  7 2026 Your Name <you@example.com> - 3.5.0-2
- Change: %post 自收敛：补齐新配置键、迁移 HA 优先级、重建 BIRD/keepalived 配置、
          按当前角色执行 apply/standby，无需人工升级窗口（可用 no-autoapply 关闭）。
- Change: keepalived.template / bird.conf.template 改为随包覆盖（不再 %config(noreplace)）。
- New: 随包安装 keepalived drop-in（After=check-gre.service）。
* Mon Dec  7 2026 Your Name <you@example.com> - 3.5.0-1
- New: 4 隧道 Full Mesh 选路矩阵（100/200/300），按主机配置 REMOTE_GWS 两条。
- New: 健康判定改为 any_bfd_up ∧ route_ok（单隧道 Up 即健康，表不完整才降权）。
- New: CEN_IF 变量，跨云 GRE 与 gre-intra 外层绑定该接口。
- New: INPUT -p gre 源白名单（对端 CEN 地址 + 同侧 HA 对端），其余 GRE 全丢。
- Change: MSS clamp 收敛到 -i gre+ / -o gre+，同子网 1500 流量不再被压到 1360。
- Change: bird.conf 去掉 persist，scan time 10 -> 1。
- Change: keepalived track_interface 增加 eth1 weight -100（闪断不 FAULT）。
- Change: status 增加引导/围栏视图与「隧道 vs BFD」逐条视图、GARP 耗时。
* Mon Dec  7 2026 Your Name <you@example.com> - 3.4.0-16
- Change: cmd_apply 接口等待 1s -> 0.2s，BFD 等待 10s -> 3s，net apply 前移到 BIRD 之前。
- Change: GARP 改为单包并发多轮（GARP_ROUNDS/GARP_INTERVAL_MS，不带 -w）。
- Change: 代理 ARP 与策略规则增删改用 ip -batch / ip -force -batch 批处理。
- Change: cleanup_policy_rules 改为一次 awk + 一次 ip -batch，并纳入 2000/2001/2005。
- Fix: standby 缺 gre-intra 时先撤引流再以退出码 2 失败，不再静默降级为直发。
- New: pref 2005 blackhole 围栏（仅 BACKUP、仅 BUSINESS_CIDR 非空）。
- New: CROSS_CLOUD_FWD 白名单链（只挂 -i gre+ 一侧）。
- New: check_gre_loop 开机预热窗（/proc/uptime 单调时钟）与 backup 单元 60s 限频自愈。
- Change: keepalived preempt_delay 30 -> 5（覆盖 3s 判定抖动窗）。
* Fri Nov 28 2026 Your Name <you@example.com> - 3.4.0-15
- Change: 备机同样运行 BIRD/BFD，跨云对端获得真正的备用路由（不再单路）。
- Change: 健康判定两侧统一为 BFD + table 100，对端故障时同时失败、不来回切。
- Change: 三角绕行守卫改为「HA_PEER_MGMT_IP 非空 + gre-intra 存在」。
- New: intra 隧道端点自动推导（外层=管理口，内层按 HA_ROLE 取 .1/.2）。
- Change: BIRD 配置优先 birdc configure 平滑重载，失败才硬重启。
- Fix: HARD reset 判据改为「birdc 无响应」或「有 BFD Up 但表空」，不再空转重启。
* Fri Nov 28 2026 Your Name <you@example.com> - 3.4.0-14
- Fix: BACKUP 侧跳过健康判定并保持 healthy，避免 track_file 降权进 FAULT。
- Fix: standby 预建跨云隧道（tunnel setup），备机不再因下一跳不可达反复被杀。
- Fix: standby 停 BIRD（而非重启），跨云对端保持单条 BFD Up / 单条路由。
- Fix: routes_ready 认表内任意路由，不再只匹配 metric 100。
- Fix: 删除 main_up=0 时手删 metric-100 路由的整段，表交还 BIRD。
- Fix: 去掉自愈分支的顶层 local（time_diff 恒空，自愈从不触发）。
- Fix: 健康判定改为 any_up，主隧道单点时不再误判。
- Fix: BFD 状态解析改为按 (IP, State) 精确匹配，不再依赖列序。
- Fix: keepalived track_file 权重 -200 -> -100，任何抖动都不会落进 FAULT。
- Fix: master/backup unit 去掉固定的 ExecStartPre sleep 2。
- Fix: standby 不再 flush table 100，切换时无需重建路由。
* Fri Oct 24 2026 Your Name <you@example.com> - 3.4.0-13
- V13: Removed 'default' routes in Table 100, strictly using /32 or CIDR.
- V13: BFD wait loop added before applying routes in cmd_apply.
- V13: Intelligent /32 mask handling for remote_ips.
- V13: MSS clamping set to 1360.
