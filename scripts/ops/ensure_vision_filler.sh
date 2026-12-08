#!/usr/bin/env bash
# Host watchdog: ensure vision worker / filler / vision-embedder stay up.
set -euo pipefail

LOG_DIR=/var/log/bookgraph
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/ensure_vision_filler.log"
ts() { date '+%F %T'; }

WORKER=${WORKER_CONTAINER:-bookgraph-worker}
FILLER=${FILLER_CONTAINER:-bookgraph-vision-filler}
EMBEDDER=${EMBEDDER_CONTAINER:-bookgraph-vision-embedder}
COMPOSE_DIR=${COMPOSE_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}
COMPOSE=(docker compose -f "$COMPOSE_DIR/docker-compose.yml")

ensure_container() {
  local name="$1"
  local service="$2"
  if docker inspect "$name" --format '{{.State.Running}}' 2>/dev/null | grep -q true; then
    echo "$(ts) $name ok" >>"$LOG"
    return 0
  fi
  echo "$(ts) starting $service ($name)" | tee -a "$LOG"
  if [[ -f "$COMPOSE_DIR/docker-compose.yml" ]]; then
    "${COMPOSE[@]}" up -d --no-deps "$service" >>"$LOG" 2>&1 || true
  fi
  if docker inspect "$name" --format '{{.State.Running}}' 2>/dev/null | grep -q true; then
    return 0
  fi
  return 1
}

if ! docker inspect "$WORKER" --format '{{.State.Running}}' 2>/dev/null | grep -q true; then
  echo "$(ts) worker $WORKER not running — docker start" | tee -a "$LOG"
  docker start "$WORKER" >/dev/null 2>&1 || true
  sleep 3
fi

ensure_container "$FILLER" vision-filler || {
  # Fallback: nohup inside worker (legacy path from reboot record).
  if docker inspect "$WORKER" --format '{{.State.Running}}' 2>/dev/null | grep -q true; then
    echo "$(ts) fallback: nohup fill_vision_queue in $WORKER" | tee -a "$LOG"
    docker cp "$COMPOSE_DIR/scripts/fill_vision_queue.py" "$WORKER:/app/scripts/fill_vision_queue.py" >/dev/null 2>&1 || \
      docker cp "$COMPOSE_DIR/scripts/fill_vision_queue.py" "$WORKER:/tmp/fill_vision_queue.py" >/dev/null
    docker exec -d "$WORKER" bash -lc \
      'cd /app && nohup python scripts/fill_vision_queue.py --loop --keep-alive --max-depth 3 --batch-limit 80 --sleep 40 --idle-sleep 300 >> /tmp/fill_vision_queue.log 2>&1 ||
       nohup python /tmp/fill_vision_queue.py --loop --keep-alive --max-depth 3 --batch-limit 80 --sleep 40 --idle-sleep 300 >> /tmp/fill_vision_queue.log 2>&1'
  fi
}

ensure_container "$EMBEDDER" vision-embedder || {
  # Fallback: run on embed worker
  EMBED_WORKER=${EMBED_WORKER_CONTAINER:-bookgraph-worker-embed}
  if docker inspect "$EMBED_WORKER" --format '{{.State.Running}}' 2>/dev/null | grep -q true; then
    echo "$(ts) fallback: nohup embed_missing_vision_images in $EMBED_WORKER" | tee -a "$LOG"
    docker cp "$COMPOSE_DIR/scripts/embed_missing_vision_images.py" \
      "$EMBED_WORKER:/app/scripts/embed_missing_vision_images.py" >/dev/null 2>&1 || true
    docker exec -d "$EMBED_WORKER" bash -lc \
      'cd /app && nohup python scripts/embed_missing_vision_images.py --loop --keep-alive --sleep 45 --idle-sleep 300 >> /tmp/embed_missing_vision.log 2>&1'
  fi
}
