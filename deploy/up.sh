#!/usr/bin/env bash
# 一键按指定 env 启动平台（默认 deploy/.env；生产可传 deploy/.env.prd）
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${1:-$ROOT/deploy/.env}"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "缺少环境配置: $ENV_FILE（可复制 deploy/.env.example）" >&2
  exit 1
fi
docker compose --env-file "$ENV_FILE" -f "$ROOT/deploy/docker-compose.yml" \
  up -d --no-deps --force-recreate platform
