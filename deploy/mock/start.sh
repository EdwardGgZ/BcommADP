#!/usr/bin/env bash
# =============================================================================
# bocom-starter/mock 一键启动脚本（本地联调）
#
#   ./start.sh                  # 默认启动 ellm + jiaoxin-mcp
#   ./start.sh --all            # 启动全部 6 个 mock
#   MOCKS="faq memory" ./start.sh
#   ./start.sh stop             # 停止上一次启动的服务
#   CONDA_ENV=xxx ./start.sh    # 换 conda 环境（默认 bocomagent）
#
# 说明：
# - 子进程串行启动会互相阻塞（原来的 `python a.py` + `python b.py` 第二行永远
#   等不到），所以这里全部后台启动、统一 wait，Ctrl-C 一次性停掉；
# - 日志写到 mock/logs/<name>.log，PID 写到 mock/logs/mock.pids；
# - 端口已被占用时跳过该服务（大概率它已经在跑）。
# =============================================================================
set -uo pipefail

cd "$(dirname "$0")" || exit 1

CONDA_ENV="${CONDA_ENV:-bocomagent}"
LOG_DIR="$PWD/logs"
PID_FILE="$LOG_DIR/mock.pids"
mkdir -p "$LOG_DIR"

# ── 工具函数 ─────────────────────────────────────────────────────────────────
port_busy() {
    local port="$1"
    (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null
}

script_of() {
    case "$1" in
        ellm)        echo mock_ellm_server.py ;;
        guwp)        echo mock_guwp_server.py ;;
        skillhub)    echo mock_skillhub_server.py ;;
        jiaoxin-mcp) echo mock_jiaoxin_mcp.py ;;
        faq)         echo mock_faq_server.py ;;
        memory)      echo mock_memory_server.py ;;
        *)           echo "" ;;
    esac
}

port_of() {
    case "$1" in
        ellm)        echo "${MOCK_ELLM_PORT:-9200}" ;;
        guwp)        echo 9300 ;;
        skillhub)    echo 9090 ;;
        jiaoxin-mcp) echo "${MOCK_JIAOXIN_PORT:-8080}" ;;
        faq)         echo "${MOCK_FAQ_PORT:-9400}" ;;
        memory)      echo "${MOCK_MEMORY_PORT:-9401}" ;;   # 避开 faq 的 9400
        *)           echo "" ;;
    esac
}

# 读取 deploy/.env 中某个变量最后一次非空赋值（不 source 整份 compose 配置）
env_file_value() {
    local key="$1" file="$2"
    [[ -r "$file" ]] || return 0
    awk -v key="$key" '
        /^[[:space:]]*#/ { next }
        {
            line = $0
            sub(/\r$/, "", line)
            sub(/^[[:space:]]+/, "", line)
            if (index(line, key "=") == 1) {
                val = substr(line, length(key) + 2)
            }
        }
        END {
            sub(/^[[:space:]]+/, "", val)
            sub(/[[:space:]]+$/, "", val)
            if (val ~ /^".*"$/ || val ~ /^\047.*\047$/) {
                val = substr(val, 2, length(val) - 2)
            }
            if (val != "") print val
        }
    ' "$file"
}

# 本地 mock 转发真实模型：未显式指定时复用 deploy/.env 的 ELLM_API_KEY
if [[ -z "${MOCK_ELLM_UPSTREAM_KEY:-}" ]]; then
    MOCK_ELLM_UPSTREAM_KEY="$(env_file_value ELLM_API_KEY "$PWD/../.env")"
fi
export MOCK_ELLM_UPSTREAM_KEY

# 只对支持 --port 的 mock 追加参数（guwp/skillhub 端口写死）
args_of() {
    local name="$1" port
    port="$(port_of "$name")"
    case "$name" in
        ellm)        echo "--host ${MOCK_ELLM_HOST:-127.0.0.1} --port $port" ;;
        jiaoxin-mcp) echo "--host ${MOCK_JIAOXIN_HOST:-127.0.0.1} --port $port" ;;
        faq)         echo "--host ${MOCK_FAQ_HOST:-127.0.0.1} --port $port" ;;
        memory)      echo "--host ${MOCK_MEMORY_HOST:-127.0.0.1} --port $port" ;;
        *)                           echo "" ;;
    esac
}

# ── stop 子命令 ──────────────────────────────────────────────────────────────
if [[ "${1:-}" == "stop" ]]; then
    if [[ -f "$PID_FILE" ]]; then
        while read -r pid; do
            [[ -n "$pid" ]] && kill "$pid" 2>/dev/null && echo "[stop] pid=$pid"
        done < "$PID_FILE"
        rm -f "$PID_FILE"
        echo "[stop] 完成"
    else
        echo "[stop] 没有记录中的 mock 进程（$PID_FILE）"
    fi
    exit 0
fi

# ── 激活 conda 环境（失败不阻断，落到当前 python） ─────────────────────────
if [[ "${CONDA_DEFAULT_ENV:-}" != "$CONDA_ENV" ]]; then
    if command -v conda >/dev/null 2>&1; then
        eval "$(conda shell.bash hook)" 2>/dev/null || true
        conda activate "$CONDA_ENV" 2>/dev/null || \
            echo "[warn] conda 环境 $CONDA_ENV 激活失败，使用当前 python: $(command -v python)"
    else
        echo "[warn] 未找到 conda，使用当前 python: $(command -v python)"
    fi
fi

# ── 选择要启动的服务 ────────────────────────────────────────────────────────
ALL_MOCKS="ellm guwp skillhub jiaoxin-mcp faq memory"
if [[ "${1:-}" == "--all" ]]; then
    MOCKS="$ALL_MOCKS"
else
    MOCKS="${MOCKS:-ellm jiaoxin-mcp}"
fi

echo "[env] python = $(command -v python)"
echo "[env] conda = ${CONDA_DEFAULT_ENV:-none}"
echo "[env] mocks = $MOCKS"
echo "--------------------------------------------------------------"

PIDS=()
STARTED=()

cleanup() {
    trap - INT TERM
    if [[ ${#PIDS[@]} -gt 0 ]]; then
        echo ""
        echo "[stop] 正在停止 ${#PIDS[@]} 个 mock ..."
        kill "${PIDS[@]}" 2>/dev/null || true
        wait "${PIDS[@]}" 2>/dev/null || true
        : > "$PID_FILE"
    fi
}
trap cleanup INT TERM

: > "$PID_FILE"
for name in $MOCKS; do
    script="$(script_of "$name")"
    port="$(port_of "$name")"
    if [[ -z "$script" || ! -f "$script" ]]; then
        echo "[skip] $name: 未知服务或脚本不存在"
        continue
    fi
    if port_busy "$port"; then
        echo "[skip] $name: 127.0.0.1:$port 已被占用"
        continue
    fi

    # shellcheck disable=SC2086
    PYTHONUNBUFFERED=1 python "$script" $(args_of "$name") \
        > "$LOG_DIR/$name.log" 2>&1 &
    pid=$!
    PIDS+=("$pid")
    STARTED+=("$name")
    echo "$pid" >> "$PID_FILE"
    echo "[start] $name  pid=$pid  port=$port  log=logs/$name.log"
done

if [[ ${#PIDS[@]} -eq 0 ]]; then
    echo "[error] 没有服务启动成功"
    exit 1
fi

# 等待服务就绪（最多 15 秒），避免固定 sleep 把慢启动服务误报为失败
for i in "${!PIDS[@]}"; do READY[i]=0; done
deadline=$((SECONDS + 15))
while [[ $SECONDS -lt $deadline ]]; do
    pending=0
    for i in "${!PIDS[@]}"; do
        if [[ "${READY[$i]}" -ne 0 ]]; then
            continue
        fi
        if ! kill -0 "${PIDS[$i]}" 2>/dev/null; then
            READY[$i]=-1
        elif port_busy "$(port_of "${STARTED[$i]}")"; then
            READY[$i]=1
        else
            pending=1
        fi
    done
    [[ $pending -eq 0 ]] && break
    sleep 1
done
echo "--------------------------------------------------------------"
for i in "${!PIDS[@]}"; do
    name="${STARTED[$i]}"
    pid="${PIDS[$i]}"
    port="$(port_of "$name")"
    if [[ "${READY[$i]}" -eq 1 ]]; then
        echo "[ ok ] $name  ->  http://127.0.0.1:$port"
    else
        echo "[fail] $name  启动失败或端口未就绪，见 logs/$name.log"
        tail -n 5 "$LOG_DIR/$name.log" 2>/dev/null | sed 's/^/       /'
    fi
done

echo "--------------------------------------------------------------"
echo "Ctrl-C 停止全部；或在另一个终端执行 ./start.sh stop"
wait
