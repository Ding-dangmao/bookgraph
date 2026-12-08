#!/usr/bin/env bash
# 重启后按顺序拉起 BookGraph 相关服务。
# 所有部署机相关的路径与地址都走环境变量，不把主机信息写进仓库：
#   BOOK_ROOT            本仓库根目录（默认由脚本位置推导）
#   STUDY_DIR            可选，study 项目目录，含 docker-compose.study.yml 时拉起
#   DOCLAYOUT_BASE_URL   可选，远程 DocLayout 服务地址，未设置则跳过探测
set -euo pipefail

BOOK_ROOT=${BOOK_ROOT:-$(cd "$(dirname "$0")/../.." && pwd)}
STUDY_DIR=${STUDY_DIR:-}
DOCLAYOUT_BASE_URL=${DOCLAYOUT_BASE_URL:-}

echo "== 1) GPU =="
nvidia-smi -pm 1 || true
nvidia-smi | head -20

if [[ -n "$DOCLAYOUT_BASE_URL" ]]; then
  echo -n "DocLayout remote: "
  curl -sf --max-time 3 "${DOCLAYOUT_BASE_URL%/}/health" && echo || echo "unreachable (检查远端 GPU 节点)"
else
  echo "DocLayout: DOCLAYOUT_BASE_URL 未设置，跳过"
fi

echo "== 2) 基础服务 =="
systemctl start docker || true
systemctl start ollama || true
sleep 2
systemctl is-active docker ollama || true

# 清掉重启前可能残留的 BLOCK，并确认 GPU 可用
if [[ -x "$BOOK_ROOT/scripts/gpu_insurance.sh" ]]; then
  rm -f /var/lib/gpu-insurance/BLOCK_VISION /var/lib/gpu-insurance/NEED_REBOOT
  "$BOOK_ROOT/scripts/gpu_insurance.sh" preflight || true
fi

echo "== 3) Docker Compose 项目 =="
up() { echo "--- $1 ---"; (cd "$2" && docker compose "${@:3}" up -d); }

up book "$BOOK_ROOT"
(cd "$BOOK_ROOT" && docker compose --profile mineru up -d mineru) || true

if [[ -n "$STUDY_DIR" && -f "$STUDY_DIR/docker-compose.study.yml" ]]; then
  up study "$STUDY_DIR" -f docker-compose.study.yml
fi

echo "== 4) 健康检查 =="
curl -sf --max-time 5 http://127.0.0.1:8088/health >/dev/null \
  && echo "bookgraph-api ok" || echo "bookgraph-api 未就绪，查看 docker logs bookgraph-backend"
