#!/usr/bin/env bash
# 根据 2026-11-29 15:42 清单拉起业务服务（重启后执行）
set -euo pipefail

echo "== 1) GPU =="
nvidia-smi -pm 1 || true
nvidia-smi | head -20
systemctl start nvidia-persistence-on.service 2>/dev/null || true
systemctl start gpu-insurance-watch.timer 2>/dev/null || true
# DocLayout 跑在另一台（.env DOCLAYOUT_BASE_URL，当前 192.168.110.242:18900），本机不要起。
echo -n "DocLayout remote: "
curl -sf --max-time 3 "${DOCLAYOUT_BASE_URL:-http://192.168.110.242:18900}/health" \
  && echo || echo "unreachable (check 2060/远端服务)"

echo "== 2) 基础服务 =="
systemctl start docker || true
systemctl start ollama || true
systemctl start topc-account-api.service || true
systemctl start topc-door.service || true
systemctl start topc-platform-registration.service || true
sleep 2
systemctl is-active docker ollama topc-account-api.service topc-door.service topc-platform-registration.service || true
# 清掉重启前可能残留的 BLOCK；确认 4090/Ollama 可用
if [[ -x /home/ddcat/o_service/book/scripts/gpu_insurance.sh ]]; then
  rm -f /var/lib/gpu-insurance/BLOCK_VISION /var/lib/gpu-insurance/NEED_REBOOT
  /home/ddcat/o_service/book/scripts/gpu_insurance.sh preflight || true
fi

echo "== 3) Docker Compose 项目（按当时 running 名单） =="
up() { echo "--- $1 ---"; (cd "$2" && docker compose "${@:3}" up -d); }

up book /home/ddcat/o_service/book
(cd /home/ddcat/o_service/book && docker compose --profile mineru up -d mineru) || true

up study /home/ddcat/o_service/ai-learning-path-generator -f docker-compose.study.yml
# topcc compose needs env file; fallback start containers
if [ -f /opt/topc-manager/deploy/.env ]; then
  up topcc /opt/topc-manager/deploy -f docker-compose.yml -f docker-compose.release.yml --env-file .env
else
  docker start topcc-server topcc-caddy topcc-keycloak topcc-invoice-ocr || true
fi
up topc-grow /opt/topc-review -f docker-compose.portal-sso.json
up topc_judging /home/TOPC_JUDGING
up archive /opt/topc-archive
up rustdesk /opt/rustdesk-server -f compose.yml
up info-agg /opt/info-agg -f compose.yml
up mediapeople /home/robot/Desktop/Project/MediaPeople

# 1Panel 应用（路径以清单为准）
# NPM 已改为容器名 / 宿主机网卡 IP，勿再填 docker bridge 容器 IP
up npm /opt/1panel/apps/nginx-proxy-manager/nginx-proxy-manager
up mysql /opt/1panel/apps/mysql/mysql
up postgres /opt/1panel/apps/postgresql/postgresql
up redis /opt/1panel/apps/redis/redis
up mongodb /opt/1panel/apps/mongodb/mongodb
up nacos /opt/1panel/apps/nacos/nacos
up browserless /opt/1panel/apps/browserless/browserless
up adguard /opt/1panel/apps/adguardhome/adguardhome

echo "== 3b) Quantify / Traditional（host 进程 + FE 容器） =="
# 后端走 start.sh；前端用 docker host 网络容器（NPM 反代 5173/5175）
(cd /home/ddcat/o_service/quantify && bash start.sh) || true
(cd /home/ddcat/o_service/traditional-knowledge-hub && bash start.sh) || true
# FE 若未在跑则补起（已占用端口则跳过）
if ! ss -ltn | awk '{print $4}' | grep -Eq '[:.]5173$'; then
  docker rm -f quantify-fe-tmp 2>/dev/null || true
  docker run -d --name quantify-fe-tmp --restart unless-stopped --network host \
    -v /home/ddcat/o_service/quantify/frontend:/app -w /app \
    node:20-bookworm npm run dev -- --host 0.0.0.0 --port 5173 || true
fi
if ! ss -ltn | awk '{print $4}' | grep -Eq '[:.]5175$'; then
  docker rm -f traditional-fe-tmp 2>/dev/null || true
  docker run -d --name traditional-fe-tmp --restart unless-stopped --network host \
    -v /home/ddcat/o_service/traditional-knowledge-hub/knowledge-hub:/app -w /app \
    node:20-bookworm npm run dev -- --host 0.0.0.0 --port 5175 || true
fi

echo "== 4) 核对 =="
docker ps --format 'table {{.Names}}\t{{.Status}}' | sort
echo
curl -sf http://127.0.0.1:11434/api/tags >/dev/null && echo ollama_ok || echo ollama_fail
curl -sf http://127.0.0.1:8088/health && echo || echo book_api_fail
curl -sf http://127.0.0.1:8800/health && echo quantify_ok || echo quantify_fail
curl -sf http://127.0.0.1:8877/api/health && echo || echo traditional_fail
curl -sf -o /dev/null -w 'fe5173:%{http_code}\n' http://127.0.0.1:5173/ || echo fe5173_fail
curl -sf -o /dev/null -w 'fe5175:%{http_code}\n' http://127.0.0.1:5175/ || echo fe5175_fail
curl -sf http://127.0.0.1:11434/api/ps | head -c 300; echo
echo DONE
