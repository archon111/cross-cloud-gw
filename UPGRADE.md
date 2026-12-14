# cross-cloud-gw 3.4.0-16 交付说明（含 15 的历史上下文）

## 产物

| 文件 | 说明 |
|---|---|
| `rpms/cross-cloud-gw-3.4.0-15.noarch.rpm` | 二进制包（已校验，内容与 `src/` 一致） |
| `rpms/cross-cloud-gw-3.4.0-15.src.rpm` | 源码包（22 个成员：21 个 Source + spec） |
| `3.4.0-13_to_3.4.0-15.patch` | 13→15 全量差异（10 个文件 / 16 个 hunk） |
| `src/` | 源码树（含 spec，可直接 `rpmbuild -ba`） |
| `build-rpm.sh` | 在 Kylin V10 / EL9 上重建 |

## 15 与 13 的差异（只看行为）

| 项 | 3.4.0-13 | 3.4.0-15 |
|---|---|---|
| 备机 keepalived | FAULT（150−200） | BACKUP / 150 |
| 备机 BIRD | 每 ~27s 被 `check_gre_loop` 杀一次 | **常驻**，`birdc configure` 平滑重载 |
| 备机跨云隧道 | 不建 | 建（`tunnel setup`） |
| 对端 BFD 会话 | 1 条 Up | **2 条 Up**（备机也响应） |
| 健康判定 | 主备口径不同 + `metric 100` 硬判 | 两侧统一 BFD + 表内任意路由 |
| intra 兜底 | 死代码（`INTRA_*` 为空） | **自动生效**（外层=管理口，内层按角色 .1/.2） |
| 主隧道闪断 | 误切到备机（6s+，备机还接不了） | 不切换，改走备隧道；对端同时有备路由 |
| 对端真挂 | 两台状态错乱 | 各掉 100，主机保持（100 vs 50） |
| 主机宕机 | 备机接不了 | 3.4s 接管，~5s 恢复 |
| 回切 | — | `preempt_delay 30` 后回切 |
| `--apply` 里的静态兜底注入 | 有（绕过 BFD） | **删除**，BFD 唯一裁决 |

## 升级步骤

> 顺序：**先备机，后主机**。主机升级会触发 `--setup-ha` 与 keepalived 重启，等于一次主动切换（约 5s）。

### 0. 备份

```bash
TS=$(date +%F-%H%M)
rpm -q cross-cloud-gw > /root/ccgw-$TS.rpmver
cp -a /opt/cross-cloud-gw /root/ccgw-$TS.opt
cp -a /etc/cross-cloud-gw /root/ccgw-$TS.etc
```

### 1. 安装

```bash
rpm -Uvh cross-cloud-gw-3.4.0-15.noarch.rpm
```

`rpm -Uvh` 不影响运行中的隧道：`%preun` 只在卸载（`$1=0`）时才执行 cleanup。

### 2. 处理 `%config(noreplace)` 的文件（**必做**）

升级不会覆盖已存在的配置文件。三个文件需要手工同步：

```bash
# a) keepalived.template：模板无站点数据，直接用包里的新版本
rpm2cpio cross-cloud-gw-3.4.0-15.noarch.rpm \
  | cpio -i --to-stdout ./etc/cross-cloud-gw/keepalived.template \
  > /etc/cross-cloud-gw/keepalived.template

# b) ha.conf：设置优先级（MASTER=200 / BACKUP=150）
sed -i 's/^HA_PRIORITY=.*/HA_PRIORITY="200"/' /etc/cross-cloud-gw/ha.conf   # 主机
sed -i 's/^HA_PRIORITY=.*/HA_PRIORITY="150"/' /etc/cross-cloud-gw/ha.conf   # 备机

# c) config.conf：内容无功能变化（只加了 intra 注释），不需要动
```

### 3. 生效

```bash
systemctl daemon-reload
/opt/cross-cloud-gw/bin/cross-cloud-gw --setup-ha      # 重新生成 keepalived.conf
systemctl enable --now bird                            # 备机必须跑 BIRD（主机本来就在跑）
systemctl restart check-gre.service
systemctl restart keepalived
```

## 验收（备机先做完再动主机）

| 检查 | 期望 |
|---|---|
| `systemctl is-active bird` | 备机 `active`，且 `systemctl status bird` 的 PID 不再变 |
| `birdc show bfd sessions` | 备机也能看到会话；对端配置到位时应为 **2 条 Up** |
| `ip -d link show gre-intra` | 存在；`ping 169.254.99.1`（或 `.2`）通 |
| `ip rule show \| grep 2000` | 备机有两条（每条跨云隧道一条） |
| `ip route show table 200` | 有 `default via 169.254.99.x dev gre-intra` |
| `cat /proc/sys/net/ipv4/conf/eth1/proxy_arp` | 备机 `0`，主机 `1` |
| `ls /run/gre-health/healthy` | 两侧都在 |
| `journalctl -u keepalived \| grep -i state` | 主机 MASTER / 备机 BACKUP，priority 200 / 150 |

切换演练与回切观察：停 MASTER 的 `keepalived` 应在 ≤5s 内完成接管；主机恢复后按 `preempt_delay`（默认 5s）回切，回切本身也是一次 ≤5s 的黑洞。

## 回滚

```bash
rpm -Uvh --oldpackage /root/cross-cloud-gw-3.4.0-13.ky10.noarch.rpm
systemctl daemon-reload
/opt/cross-cloud-gw/bin/cross-cloud-gw --setup-ha
systemctl restart check-gre.service keepalived
```

若没有 13 的二进制包，用 `3.4.0-13_to_3.4.0-16.patch` 反向应用，或直接恢复 `/root/ccgw-*.opt` 与 `/root/ccgw-*.etc`。

## 15 -> 16 的额外注意

- 升级后必须确认 `BUSINESS_CIDR` 与业务子网一致（仓库默认 `192.0.2.0/27`，是 RFC 5737 占位，部署时改成真实业务子网，如 `10.x.y.0/27`）；留空则兜底规则不限目的、且不安装 2005 围栏。
- 备机若缺 `gre-intra`，`cross-cloud-gw-backup.service` 会显示 `failed`（退出码 2）。
  这是预期行为：此时备机不再具备安全接管能力，必须先修复 `HA_PEER_MGMT_IP` / `gre-intra`，而不是忽略告警。
  `check_gre_loop` 在 intra 恢复后会以 60s 限频自动重启该单元。
- `preempt_delay` 由 30 改为 5：软降权接管 ≈5s；硬宕机仍走 `ms_down_timer`（≈3.4s），不受影响。
- 新增 `CROSS_CLOUD_FWD` 白名单链。验收：`iptables -S CROSS_CLOUD_FWD` 应看到
  `-o eth1 -j ACCEPT` + 每条跨云隧道一条 `-i <tun> -o gre-intra -j ACCEPT` + 末尾 `-j DROP`。
- 验收目标：主机停 keepalived 到备机接管 ≤4s；`ip rule show | grep -c '^2005:'` 备机 = 隧道条数、**主机 = 0**。

## 16 -> 3.5.0 的额外注意

**3.5.0-2 起升级无需人工窗口**，`%post` 会自收敛（顺序见下）：

1. 补齐 `config.conf` 缺失的新键（`BUSINESS_CIDR` / `CEN_IF` / `GARP_ROUNDS` / `GARP_INTERVAL_MS` / `HEALTH_STABLE_SEC`），幂等追加；
2. `HA_PRIORITY` 迁移：旧默认 `150` 按 `HA_ROLE` 改写（MASTER=200 / BACKUP=150），改前留 `ha.conf.rpmsave.<时间戳>`；其它值保持不动；
3. `keepalived.template` / `bird.conf.template` 已是普通文件（非 `%config(noreplace)`），升级随包覆盖；
4. 重装 keepalived drop-in（`After=check-gre.service`）并 `daemon-reload`；
5. `lib/bird setup` 重建 `/etc/bird/bird.conf`（`birdc configure` 平滑重载）；
6. `--setup-ha` 重生成 `keepalived.conf` 并 `systemctl reload keepalived`；
7. 按当前角色执行 `--apply`（MASTER）或 `--standby`（BACKUP），数据面立即切到新规则。

**唯一仍要人工确认的**（因为属于站点数据，包不该猜）：

- `REMOTE_GWS` 必须每台 2 条、metric 按矩阵：
  `GW-X1: GW-Y1=100 / GW-Y2=200`；`GW-X2: GW-Y1=200 / GW-Y2=300`；
  `GW-Y1: GW-X1=100 / GW-X2=200`；`GW-Y2: GW-X1=200 / GW-X2=300`。
- `LOCAL_MGMT_IP` 与 `ha.conf` 的 `HA_PEER_MGMT_IP` 必须已是本机/对端正确值（3.4.x 起就一直要求）。

**开关**：`touch /etc/cross-cloud-gw/no-autoapply` 可让 `%post` 跳过第 6/7 步（只想换包不动数据面时用）。

**升级后自检**：`cross-cloud-gw -s` 应出现 `Steering & guard` 与 `Tunnels vs BFD` 两段；
`iptables -t mangle -S FORWARD | grep TCPMSS` 应只有 `-i gre+` / `-o gre+` 两条；
`iptables -S INPUT | grep gre` 应有每条对端一条 ACCEPT + 末尾 DROP。

## 3.5.0-2 -> 3.5.0-3 的额外注意

`rpm -Uvh` 即可，`%post` 顺序已调整并覆盖三种状态：

| 状态 | `%post` 行为 |
|---|---|
| MASTER 单元 active | 重建 BIRD → **重启 check-gre（杀掉旧版驻留循环）** → 重生成 keepalived.conf + reload → `--apply` |
| BACKUP 单元 active | 同上，末尾 `--standby` |
| 两个单元都未 active（FAULT 态） | 按 `ha.conf` 的 `HA_ROLE=BACKUP` 补执行一次 `--standby`，清掉残留代理 ARP 并装好 2000/2005 |
| `check-gre` 处于 failed | 先 `reset-failed` 再 `restart`，升级后不会一直粘在 failed |

行为变化：

- **GARP 可能被推迟**：冷启动时 `table 100` 为空，`net apply` 不再发 GARP，而是写 `/run/gre-health/garp.pending`；`check_gre_loop` 一旦 `route_ok` 成立就补发。`cross-cloud-gw -s` 的 `garp.last` 为空时先看有没有 `garp.pending`。
- **降权更快**：BFD 全断时每轮最多 1 次 ping（轮询下沉到 BFD Down 的隧道），降权从 ~9s 回到 ~4.5–6s；可用 `PING_TIMEOUT` 调整（默认 1，设 0.5 更快）。
- **代理 ARP 全量清理**：`--standby` / `cleanup` 现在清空 `eth1` 上**所有** proxy 条目（含已从 `remote_ips.conf` 删除的历史 VIP），不再只删当前列表。
- **GRE 白名单可热改**：修改 `REMOTE_GWS` 后重新 `--apply/--standby` 会先清掉 INPUT 上全部 `-p gre` 规则再按新配置重建，旧对端 IP 不会残留。

## 尚未解决的前提

| 项 | 现状 | 影响 |
|---|---|---|
| 一侧跨云隧道 BFD 长期 Down（站点数据，需现场核实） | 未查 | 跨云仍单路；备机参与后仍以实际 BFD 为准，这条隧道本身要修 |
| 对端是否配了到本侧备用 GW 的隧道 | 未知 | 未配则备用 GW 的 BFD 起不来，退化回"单条路由"，不会更差但也没冗余 |
| intra 默认走管理口（CEN） | 自动推导 | 若希望走业务口，显式填 `LOCAL_INTRA_IP`/`PEER_INTRA_IP`（此时会绑 `dev eth1`） |
| 对端的 `gre-intra` | 未知 | 回程接力依赖它；对端没建则跨云备路只在单侧生效 |
