# cross-cloud-gw 运维手册

适用于 [main · 2b7f8fb](https://github.com/archon111/cross-cloud-gw/tree/2b7f8fb6289df0916bc8d2f130f551d5da67e3f1) 的 RPM 3.5.0-3，按四网关、BIRD 2、Keepalived 和单播 VRRP 部署整理。修复分支的行为不计入本手册。下文命令在 Linux 网关上执行，使用实际接口名、表号和站点地址。示例地址来自测试网段。生产巡检只探测网关及隧道，不依赖业务主机响应。

| 现场任务 | 建议先看 |
|---|---|
| 例行巡检、确认哪台在转发 | 第 1 节，主备状态对照表 |
| 单条 GRE Down、备机收到包但业务不通 | 第 2 节，先查实际路由，再分段抓包 |
| 初始化四台网关 | 第 3 节，先准备站点参数，最后接入业务 |
| 增删业务地址 | 第 4 节，先备后主，禁在备机执行 `--reload-ips` |
| 计划切换、升级、回退 | 第 5 节，先保存现场并核实对端可承载 |

## 1. 值班速查

**先判断故障范围，再决定是否变更。** 同一侧两台网关都要查。同一时间只操作一台，先留证，确认对端能接管再安排变更。下面的首轮检查只读取状态。

```bash
date -Is
hostname
rpm -q cross-cloud-gw bird keepalived
/opt/cross-cloud-gw/bin/cross-cloud-gw -s
systemctl show -p Id -p ActiveState -p SubState -p Result \
  cross-cloud-gw-master.service cross-cloud-gw-backup.service \
  bird.service keepalived.service check-gre.service
ip -br address
ip -d link show gre-intra
birdc show bfd sessions
ip -4 rule show
ip -4 route show table 100
ip -4 route show table 200
ip neigh show proxy dev eth1
sysctl net.ipv4.conf.eth1.proxy_arp net.ipv4.ip_forward
iptables -nvxL CROSS_CLOUD_FWD
journalctl --since '-15 min' -u keepalived -u bird -u check-gre \
  -u cross-cloud-gw-master -u cross-cloud-gw-backup --no-pager
```

| 检查项 | 当前主网关 | 当前备网关 |
|---|---|---|
| 运行角色 | master 单元 active，backup 不活跃 | backup 单元 active，master 不活跃 |
| 代理 ARP | eth1 为 1，清单内的远端 IP 有代理条目 | eth1 为 0，无远端业务代理条目 |
| 本侧发往远端 | 每个远端 IP 通常有一条从 1000 开始的规则查表 100 | 无这组出向引流规则 |
| 跨云路径 | 正常有两条 BFD Up，表 100 覆盖远端清单 | 同样保持两条 BFD 和表 100 热备 |
| 同侧中转 | 无 2000、2005 规则，表 200 可为空或不存在 | 每条业务 GRE 各有一条 2000 查表和一条 2005 黑洞规则，表 200 默认走 gre-intra |
| 健康与日志 | 检查 healthy、BIRD PID 和重启日志 | 同样检查，另查 backup 单元是否 failed |

角色单元是 `Type=oneshot` 加 `RemainAfterExit=yes`，`active (exited)` 可以正常。`ha.conf` 的 `HA_ROLE` 只代表配置身份，接管后可能与运行角色相反。`-s` 所示星号取第一个 UP 接口，角色日志只回查约一小时。判断时对照两台机器的单元、代理 ARP、规则和实际选路。两台都在引流、两台都不引流或同一台两个角色都 active 时，暂停地址变更和升级。

**不要将下列命令当作常规修复。** 备机执行 `--reload-ips` 会进入主机逻辑。`--apply` 会打开代理 ARP 并可能发送 GARP。`--standby` 会撤掉引流。`--cleanup` 和卸载 RPM 可能停止服务、删除配置、清空代理项及匹配前缀的隧道。停止 Keepalived 本身不能证明旧主已经撤销代理或停止转发。

## 2. 快速定位丢包

### 先核对控制面和内核是否走同一条路

下面以 X 侧主机为观察点。SRC 是业务报文原始源地址，DST 是对侧业务地址。`ip route get` 只查询内核，带上源和入接口才能模拟实际转发。

```bash
SRC=192.0.2.10
DST=198.51.100.10
birdc show bfd sessions
birdc show route for "$DST" all
ip -4 route show table 100 exact "$DST/32"
ip -4 route get "$DST" from "$SRC" iif eth1
ip -4 rule show
```

1. 检查 BFD 是否对正确的隧道内层对端报 Up。GRE 设备 UP 只能证明本地设备已启用。
2. 在 BIRD 输出中找带星号的下一跳，再核对表 100 和实际查询的 `dev`。同一目的有多条不同 metric 路由时，特别检查低 metric 的旧下一跳是否仍被内核选中。
3. 如果 BFD 已确认直连 Down，BIRD 已选交叉路径，内核仍走直连，优先处理选路不一致。保留两侧原始输出、变更时间、版本和日志。不要先清整张表、强杀 BIRD 或调整 VRRP 心跳。
4. 如果只有个别地址异常，逐项核对两台同侧网关的清单、生成文件、BIRD、内核、策略规则和主机代理项。裸 IPv4 与同址 /32 是同一主机路由。

[基线实验](https://github.com/archon111/cross-cloud-gw/actions/runs/52723749558)中直连先建立时，断链约 0.87 秒后已观测到 BFD Down，8 秒后内核仍选失效路径。先后加入的两组测试地址一起中断，路由仍存在。此为隔离实验现象，不能当成现场根因或切换时限。

### 备网关收到报文，业务机没有收到

```text
正常       X 业务机 → X1 → 直连 GRE → Y1 → Y 业务机
直连中断   X 业务机 → X1 → 交叉 GRE → Y2 → gre-intra → Y1 → Y 业务机
可能回程   Y 业务机 → Y1 → 交叉 GRE → X2 → gre-intra → X1 → X 业务机
```

按现场约束，云平台会拦截备机直接从 eth1 交付的跨云报文。保留同侧 GRE 封装。以下只观察已有业务流量，按授权限定抓包范围。每个抓包命令在对应机器单独执行，必要时并行观察。

```bash
# Y2 上检查入向业务 GRE、策略查表和发往 Y1 的中转
SRC=192.0.2.10
DST=198.51.100.10
IN=grex1
ip route get "$DST" from "$SRC" iif "$IN"
ip -4 route show table 200
ip -s link show gre-intra
iptables -nvxL CROSS_CLOUD_FWD
timeout 10 tcpdump -ni "$IN" -c 20 "src host $SRC and dst host $DST"
timeout 10 tcpdump -ni gre-intra -c 20 "src host $SRC and dst host $DST"
```

```bash
# Y1 上确认解封装和交付
SRC=192.0.2.10
DST=198.51.100.10
ip route get "$DST" from "$SRC" iif gre-intra
timeout 10 tcpdump -ni gre-intra -c 20 "src host $SRC and dst host $DST"
timeout 10 tcpdump -ni eth1 -c 20 "src host $SRC and dst host $DST"
```

| 现象 | 下一步 |
|---|---|
| Y2 业务 GRE 有包，gre-intra 没包 | 查 BUSINESS_CIDR 是否覆盖 Y 业务网段、入接口名、2000 和 2005 规则、表 200 和转发链计数 |
| Y2 gre-intra 发包，Y1 没收 | 核对同侧外层地址、内层 /30、接口绑定、GRE 放行及 MTU。仅向真实同侧隧道对端做少量探测 |
| Y1 gre-intra 收包，eth1 没包 | 查到本地业务 IP 的实际出口、ip_forward、rp_filter、FORWARD 和邻居解析 |
| Y1 eth1 已发，业务机没包 | 结合云侧流日志、网卡转发限制、业务安全组和回程继续定位。保留同一时间段证据 |
| 备机角色单元 failed，提示缺 intra | 视为中转不可用。先恢复同侧通道，核对表 200 和防护规则后再允许维护主机。当前版本缺少 intra 时可能连 2005 都没有 |

### 角色异常或链路波动

- **单条跨云路径断开。** 保持当前角色、检查另一条路径和对端备机中转。即使业务正常也记录冗余丢失。
- **当前主网关两条都断。** 同时核对同侧备机的可用隧道和实际角色。备机有路径时目标是接管，只有一条时标记降级。不能只凭本机状态强制对端升主。
- **主备跨云路径全部断。** 现场目标是保持角色和代理 ARP，优先恢复承载网。逐端观察实际状态，避免反复手动切换。
- **疑似双主。** 在两台管理口分别只读检查 `timeout 10 tcpdump -ni eth0 -c 15 'ip proto 112'`，对照通知日志、代理项和 GARP 来源。正常备机不持续发通告。先按现场授权隔离已确认的异常引流节点，再恢复单主，禁止同时强制两端为主。
- **健康文件反复消失。** 查 `/var/log/cross-cloud-gw/health.log`、`journalctl -u bird` 和 BFD 原始输出。主机路由可能省略 /32，查询超时也可能被误判为全断。不要用手工 touch 健康文件掩盖故障。

## 3. 配置和首次部署

### 站点参数清单

| 文件或路径 | 内容与核对方法 |
|---|---|
| `/etc/cross-cloud-gw/config.conf` | 本机外层地址 LOCAL_MGMT_IP、承载口 CEN_IF、业务口 BUSINESS_IF、本地 BUSINESS_CIDR、REMOTE_GWS、MTU、路由表及 GARP 参数 |
| `/etc/cross-cloud-gw/ha.conf` | 本机配置身份 HA_ROLE、同侧对端 HA_PEER_MGMT_IP、优先级 HA_PRIORITY、组号 HA_VRRP_ID 和认证值 HA_AUTH_PASS。仅授权人员读取 |
| `/etc/cross-cloud-gw/remote_ips.conf` | 本侧要代理的对侧业务主机 IP，每行一个裸 IPv4。末行有换行符。两台同侧网关清单一致 |
| `/etc/bird/bird.conf`、`/etc/bird/routes.conf` | 由模板和主机清单生成。检查实际内容，持久改动应在来源文件进行 |
| `/etc/keepalived/keepalived.conf` | 由 HA 配置和模板生成。模板接口写为 eth0。变更承载口必须一同核查此处 |
| `/run/gre-health/` | healthy 为脚本状态标记。garp.pending 表示待补发，garp.last 记录发送脚本耗时和轮数，不能证明客户端已更新 |
| `/var/log/cross-cloud-gw/` | main、net、tunnel、bird、health、ha-switch 等日志。RPM 自带轮转配置，每周轮转，保留 4 份 |

每条 `REMOTE_GWS` 的字段按 `对端外层IP:本端隧道IP:对端隧道IP:metric:名称` 排列。以下为仓库样例对应关系，外层地址由站点提供。每台只配置与自己相连的两条，内层两端 /30 互为本端和对端，名称在本机唯一。

| 跨云端点 | X 端内层 | Y 端内层 | 配置 metric |
|---|---|---|---:|
| X1 ↔ Y1 | 169.254.1.1 | 169.254.1.2 | 100 |
| X1 ↔ Y2 | 169.254.3.1 | 169.254.3.2 | 200 |
| X2 ↔ Y1 | 169.254.4.1 | 169.254.4.2 | 200 |
| X2 ↔ Y2 | 169.254.2.1 | 169.254.2.2 | 300 |

- X1、Y1 分别为各组初始主机，优先级示例 200。X2、Y2 初始为备机，示例 150。同组使用一致的 VRID、认证和通告间隔，单播对端指向同侧伙伴。
- 同侧 `gre-intra` 默认走管理口，配置身份 MASTER 取 169.254.99.1，BACKUP 取 169.254.99.2。两端需互为对端。确认与已有地址无冲突。显式同时指定 LOCAL_INTRA_IP 和 PEER_INTRA_IP 时脚本改绑业务口。
- 四条跨云与两条同侧 GRE 都需要允许对应端点间的 IP 协议 47。同侧 VRRP 为 IP 协议 112。检查各端路由、源目的检查限制、防火墙和反向路径过滤。项目使用 GRE 保留原始地址，依靠站点承载网提供隔离和所需保护。
- `BUSINESS_CIDR` 必须填本地实际业务网段。默认 192.0.2.0/27 是示例。留空会扩大中转匹配并跳过 2005 规则。默认 GRE MTU 1476，TCP MSS 规则为 1360，需核对实际承载网 MTU。
- 默认表 100、200 和规则优先级 1000–1099、2000、2005 必须与其他用途隔离。默认出向规则清理范围只有 100 个编号，超过前先规划并验证范围。
- 部署脚本会改 sysctl、INPUT 的 GRE 匹配规则、FORWARD 和 TCPMSS。部署前保存现状，在专用网关使用。不要把含认证值的配置或未脱敏的抓包放入公共工单。

### 首次部署流程

在与目标系统匹配的构建环境安装 rpm-build、rpmdevtools 和 systemd 宏。仓库根目录执行 `bash build-rpm.sh`，产物位于 `rpms/`。以实际 spec 和 `rpm -qp` 结果确认版本，历史 UPGRADE.md 和构建脚本注释含旧版示例。

1. 在维护窗口准备 BIRD 2、Keepalived、iproute、iptables、iputils 等 RPM 依赖。使用站点批准的包进行 `rpm -K "$PKG"`、`rpm -qp "$PKG"` 及 `rpm -Uvh --test "$PKG"` 检查，确认包内容、来源和版本，再执行 `rpm -Uvh "$PKG"`。PKG 应为具体包路径。安装后脚本可能立即操作服务。
2. 先完成四台机器的站点参数核对。避免把未配置的网关接到生产流量。以下命令仅适用于首次初始化的专用节点，任何命令失败先停止并检查日志。

```bash
GW=/opt/cross-cloud-gw/bin/cross-cloud-gw
CFG=/etc/cross-cloud-gw
bash -n "$CFG/config.conf"
bash -n "$CFG/ha.conf"
"$GW" --check-config
"$GW" --setup-ha
keepalived -t -f /etc/keepalived/keepalived.conf
```

3. `--check-config` 仅做格式和部分键名检查。另行验证业务地址、模板输出、VRRP 跟踪文件、设备名、优先级及路由。`--setup-ha` 会覆盖生成文件。不要在运行节点直接重跑初始化步骤。
4. 在尚未接入业务且禁止引流的初装环境逐台准备隧道和 BIRD，并确认操作前没有其他服务共用这些配置。使用包内 `lib/bird setup` 会尝试重载或重启。`--setup-bird` 还会生成 systemd 单元，应先核对现场服务路径，避免覆盖发行版定制。

```bash
/opt/cross-cloud-gw/lib/tunnel setup
/opt/cross-cloud-gw/lib/bird setup
bird -p -c /etc/bird/bird.conf
systemctl enable --now bird.service
birdc show bfd sessions
ip route show table 100
```

5. 四台完成后检查两条跨云会话及同侧隧道，在每个站点协调启用 `systemctl enable --now check-gre.service`，确认检查进程稳定，再启用 `systemctl enable --now keepalived.service`。由 Keepalived 的通知脚本启动角色单元，不要把主备两个单元同时设成开机自启。核对第 1 节全部项目，完成双向验证后再交付。
6. 模板默认 `advert_int 1`、`preempt_delay 5`，没有显式的 v2/v3 配置选择或三隧道回切门槛。配置值不能当作实测恢复时间。以最终配置、Keepalived 校验、运行日志与现场演练为准。尤其要在隔离环境验证健康文件变化是否真的影响有效优先级。模板引用 `track_file`，检查脚本仅创建或移除空文件，文件存在不能证明 Keepalived 跟踪生效。

## 4. 人工增删业务 IP

**仅修改需要访问这些远端 IP 的一侧。** 例如 Y 侧新增业务 IP，在 X1 和 X2 的远端清单同步维护。每个地址都要确认业务归属、网段、无冲突以及反向路径。操作时以当前主备身份决定顺序。

1. 记录两台当前角色、路由、代理项和 BFD，按第 5 节备份。在变更副本中编辑，不直接截断运行文件。一行一个裸 IPv4，保留最后换行。现版生成器会自行追加 /32，带掩码可能生成非法前缀。不要提交空清单或未经确认的大量删除。
2. 用下列命令在每台机器上校验变更副本。将 NEXT 指向已准备好的本机副本。输出差异有内容时 `diff` 返回 1 代表存在差异，应人工核实。

```bash
CFG=/etc/cross-cloud-gw
NEXT="$CFG/remote_ips.conf.next"
python3 - "$NEXT" <<'PY'
import ipaddress, pathlib, sys
s = pathlib.Path(sys.argv[1]).read_text()
if not s.endswith("\n"):
    raise SystemExit("缺少末尾换行")
ips = [v.split("#", 1)[0].strip() for v in s.splitlines()]
ips = [str(ipaddress.IPv4Address(v)) for v in ips if v]
if not ips or len(set(ips)) != len(ips):
    raise SystemExit("清单为空或含重复地址")
print("有效地址数", len(ips))
PY
diff -u "$CFG/remote_ips.conf" "$NEXT"
```

3. 先在当前备机原子替换清单，保留属主、权限和安全上下文。再次查角色，确认仍是备机、同侧隧道可用，在受控窗口按需使用 `/opt/cross-cloud-gw/lib/bird setup` 刷新路由。**不要在 main 的备机执行 `--reload-ips`。** 核对备机没有代理项、表 200 仍在且 2000/2005 规则正确。
4. 备机验收通过后，在当前主机替换清单。尽量先用 `/opt/cross-cloud-gw/lib/bird setup` 准备新路由并核对每个新增目的。确认仍为唯一主机后，按维护窗口操作 `/opt/cross-cloud-gw/lib/net apply` 重建代理和规则，期间可能影响已有流量。角色发生变化立即停止，按实际角色重新评估。现版 `--reload-ips` 会先执行 net apply 再处理 BIRD，不能保证新增路由已就绪。
5. 删除地址时还要核对 `ip neigh show proxy dev eth1`。现版 apply 会写入清单，但不会主动清除全部旧代理。只允许在确认该 IP 已退出服务、属于本项目且规则和路由均已撤销后，定向清理对应残留代理项，不要全量冲洗。
6. `check_gre_loop` 启动时读取清单。变更成功后逐台安排 `systemctl restart check-gre.service`，每次等预热结束并核对角色、路由和日志。留意重启会重建健康状态，不能当成无影响操作。再次比对两台清单和运行状态。失败时恢复已备份的旧清单，按当前角色重新生成、复查。

## 5. 维护、升级与回滚

### 变更前保存证据

使用受限目录保存每台机器的独立快照，包含敏感配置，不要上传到公共仓库。另保留已验证、可回滚的原版本 RPM。

```bash
umask 077
D="/root/ccgw-$(hostname -s)-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$D"
rpm -q cross-cloud-gw bird keepalived > "$D/versions.txt"
cp -a /etc/cross-cloud-gw "$D/"
cp -a /etc/bird "$D/"
cp -a /etc/keepalived "$D/"
ip -4 rule show > "$D/rules.txt"
ip -4 route show table all > "$D/routes.txt"
ip neigh show proxy > "$D/proxy.txt"
iptables-save > "$D/iptables.txt"
birdc show bfd sessions > "$D/bfd.txt"
cross-cloud-gw -s > "$D/status.txt"
```

### 计划切换

- 先确认当前备机能走两条跨云路径，gre-intra 双向可达，BIRD、表 100、表 200 和防护规则正确。任一条件不满足先修复。保留独立管理通道和回退手段。
- main 没有原子手工切换命令。采用站点已验证的维护和隔离流程，避免旧主继续引流。不要只停 Keepalived 或直接在对端执行 `--apply`。Keepalived 角色通知、服务单元、代理 ARP 和实际数据流应逐项确认。
- 接管后记录旧主退出、新主代理生效和流量恢复的时间。检查对端备用路径。恢复旧主前核对两条跨云 GRE 与同侧隧道，注意抢占可能引发第二次流量变化。

### 滚动升级

1. 比对旧包、新包与 `rpm -qp --scripts "$PKG"`，先做 `rpm -Uvh --test "$PKG"`。确认备份和回退介质。按实际备机先、实际主机后逐台做，每一步都要保证另一台能承载业务。
2. 维护窗口内执行 `rpm -Uvh "$PKG"`。3.5.0-3 的 %post 会补配置键、按条件调整优先级、重建 BIRD、重启已运行或失败的健康检查、按配置重建并尝试重载 Keepalived，再按角色应用网络。部分命令忽略错误。`/etc/cross-cloud-gw/no-autoapply` **只跳过最后的角色应用**，其余步骤及 sysctl 仍可能执行。
3. 检查 `.rpmnew`、`.rpmsave*` 和本地差异。config.conf、ha.conf、remote_ips.conf 采用 noreplace，两个模板随包覆盖。通过第 1 节检查，确认无 BIRD 重启循环、无误抢占和双向异常，才继续下一台。
4. 失败立即停更。由仍健康的对端维持服务。确认旧配置、旧包脚本与依赖后，在已隔离的故障节点先用 `rpm -Uvh --oldpackage --test "$OLD_PKG"` 演练依赖，再按已批准方案执行 `rpm -Uvh --oldpackage "$OLD_PKG"`。恢复该节点的站点配置，核对生成文件和 systemd 单元，依据实际角色恢复并逐项验收。不要直接把旧主配置复制给备机。

## 6. 告警和交接

建议单独记录链路冗余、可转发状态与角色变化。单条 BFD Down、gre-intra 不通、角色矛盾、表 100 缺项或错误选路、备机缺规则、BIRD 频繁重启均应告警。心跳正常但双方路径全断、只有一条通路仍接管、三条通路恢复后才回切，是现场期望，不能当作 main 已经保证的能力。

交接记录至少包含故障起止时间及时区、四台网关实际角色、故障链路、BFD 快照、BIRD 最优下一跳、内核实际出口、代理与中转规则、最近配置变更、已采取措施、回退条件和未恢复的冗余。避免记录认证值和业务报文内容。

### 源码索引

- [安装、升级和卸载](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/cross-cloud-gw.spec) · [配置样例](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/src/config.conf) · [命令入口](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/src/cross-cloud-gw)
- [选举模板](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/src/keepalived.template) · [角色通知](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/src/cross-cloud-gw-ha-switch) · [健康判定](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/src/check_gre_loop)
- [隧道](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/src/tunnel) · [策略、代理和中转](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/src/net) · [BIRD 生成器](https://github.com/archon111/cross-cloud-gw/blob/2b7f8fb/src/bird)
