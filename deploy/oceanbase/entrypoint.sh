#!/usr/bin/env bash
# 本地 OceanBase 容器入口包装。
#
# 背景：obd 的部署配置（/root/.obd/cluster/obcluster/*.yaml）在首次部署时
# 固化当时的容器 IP。容器重建后 Docker 会重新分配 IP，obd 用旧 IP 做 SSH
# 状态检查会失败（OBD-1013），observer 起不来。这里在每次启动时把配置里的
# IP 改写为当前容器 IP；同时 OceanBase 运行态元数据也绑定节点地址，因此
# docker-compose.yml 固定了 oceanbase 的容器地址（OCEANBASE_IP 可配置），
# 避免重建后运行态集群因地址漂移无法选举 leader。生产 OB 是外部独立实例，不走此脚本。
set -euo pipefail

CURRENT_IP="$(hostname -i | awk '{print $1}')"
OBD_DIR="/root/.obd/cluster/obcluster"

if [[ -n "${CURRENT_IP}" && -f "${OBD_DIR}/config.yaml" ]]; then
    # 取出配置里固化的旧 IP（servers 列表首个 IPv4）。
    OLD_IP="$(grep -oE '([0-9]{1,3}\.){3}[0-9]{1,3}' "${OBD_DIR}/config.yaml" | head -n1 || true)"
    if [[ -n "${OLD_IP}" && "${OLD_IP}" != "${CURRENT_IP}" ]]; then
        echo "[ob-entrypoint] obd IP 漂移 ${OLD_IP} -> ${CURRENT_IP}，重写部署配置"
        sed -i "s/${OLD_IP}/${CURRENT_IP}/g" \
            "${OBD_DIR}/config.yaml" \
            "${OBD_DIR}/inner_config.yaml" 2>/dev/null || true
    fi
fi

# obd 通过 ssh 登录做环境检查，ssh 会话经 PAM 套用 /etc/security/limits.d，
# 会覆盖容器的 ulimit；这里在启动 sshd 前显式放宽 nofile / stack，避免 OBD-1007。
cat > /etc/security/limits.d/99-oceanbase.conf <<'EOF'
* soft nofile 655360
* hard nofile 655360
* soft stack unlimited
* hard stack unlimited
EOF

# 交给镜像原入口：sshd + 官方启动脚本（与镜像 ENTRYPOINT 等价）。
/usr/sbin/sshd
exec bash /root/boot/start.sh
