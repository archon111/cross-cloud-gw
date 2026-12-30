#!/bin/bash
# Destructive commands are confined to a fresh, private network namespace.
set -euo pipefail
uname -sr
for bin in ip iptables arping ping tcpdump bird birdc keepalived; do
    command -v "$bin"
done
bird --version
keepalived --version 2>&1 | head -n 1 || true
ip -Version
iptables --version

ns="gw-probe-$$"
ip netns add "$ns"
trap 'ip netns del "$ns"' EXIT
ip netns exec "$ns" bash -euc '
    ip link set lo up
    ip link add underlay type veth peer name peer0
    ip address add 192.0.2.1/30 dev underlay
    ip link set underlay up
    ip link set peer0 up
    ip tunnel add gre-test mode gre local 192.0.2.1 remote 192.0.2.2 dev underlay
    ip link set gre-test up
    sysctl -qw net.ipv4.ip_forward=1
    ip rule add pref 2000 iif gre-test lookup 200
    ip rule add pref 2005 iif gre-test blackhole
    iptables -I FORWARD -i gre-test -j DROP
    iptables -C FORWARD -i gre-test -j DROP
    ip -d link show gre-test
'
