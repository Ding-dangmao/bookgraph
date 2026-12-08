#!/usr/bin/env bash
# 4090 保险：预检 / 看门狗 / 软恢复（不自动硬重启机器）
# 用法:
#   gpu_insurance.sh preflight   # 跑 VLM 前
#   gpu_insurance.sh watch-once  # systemd timer 调用
#   gpu_insurance.sh soft-recover
#   gpu_insurance.sh status
#   gpu_insurance.sh install     # 装 systemd + ollama 限并发
set -euo pipefail

STATE_DIR="${GPU_INSURANCE_STATE:-/var/lib/gpu-insurance}"
LOG_DIR="${GPU_INSURANCE_LOG:-/var/log/gpu-insurance}"
FLAG_OK="$STATE_DIR/ok"
FLAG_BLOCK="$STATE_DIR/BLOCK_VISION"
FLAG_REBOOT="$STATE_DIR/NEED_REBOOT"
LOG_FILE="$LOG_DIR/watchdog.log"
OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
SMI_TIMEOUT="${SMI_TIMEOUT:-8}"
OLLAMA_TIMEOUT="${OLLAMA_TIMEOUT:-8}"
WORKER_NAME="${WORKER_NAME:-bookgraph-worker}"
# 连续失败次数触发软恢复
FAIL_STREAK_FILE="$STATE_DIR/fail_streak"
SOFT_AFTER="${SOFT_AFTER:-2}"

mkdir -p "$STATE_DIR" "$LOG_DIR"

log() {
  local msg="[$(date '+%F %T')] $*"
  echo "$msg" | tee -a "$LOG_FILE" >/dev/null
  echo "$msg"
}

mark_ok() {
  rm -f "$FLAG_BLOCK" "$FLAG_REBOOT"
  echo "ok $(date -Iseconds)" >"$FLAG_OK"
  echo 0 >"$FAIL_STREAK_FILE"
}

mark_block() {
  local reason="$1"
  echo "$reason $(date -Iseconds)" >"$FLAG_BLOCK"
  rm -f "$FLAG_OK"
}

mark_reboot() {
  local reason="$1"
  echo "$reason $(date -Iseconds)" >"$FLAG_REBOOT"
  mark_block "need_reboot:$reason"
}

bump_fail() {
  local n=0
  [[ -f "$FAIL_STREAK_FILE" ]] && n="$(cat "$FAIL_STREAK_FILE" 2>/dev/null || echo 0)"
  n=$((n + 1))
  echo "$n" >"$FAIL_STREAK_FILE"
  echo "$n"
}

smi_ok() {
  timeout "$SMI_TIMEOUT" nvidia-smi -L >/dev/null 2>&1
}

smi_query() {
  # util,mem_used,mem_total,temp,persist
  timeout "$SMI_TIMEOUT" nvidia-smi \
    --query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,persistence_mode \
    --format=csv,noheader,nounits 2>/dev/null || true
}

ollama_ok() {
  timeout "$OLLAMA_TIMEOUT" curl -fsS "$OLLAMA_URL/api/tags" >/dev/null 2>&1
}

dmesg_xid() {
  # 自开机以来的 Xid（关注 79 等）
  dmesg -T 2>/dev/null | grep -iE 'NVRM: Xid|nvidia.*Xid' | tail -5 || true
}

recent_xid() {
  # 近 30 分钟内核日志里是否有 Xid（journal 优先）
  if journalctl -k --since '30 min ago' 2>/dev/null | grep -qiE 'NVRM: Xid|Xid'; then
    return 0
  fi
  # fallback: dmesg 有任意 Xid 且 nvidia-smi 已挂
  if ! smi_ok && dmesg_xid | grep -q .; then
    return 0
  fi
  return 1
}

pause_worker() {
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx "$WORKER_NAME"; then
    docker pause "$WORKER_NAME" 2>/dev/null || docker stop "$WORKER_NAME" 2>/dev/null || true
    log "paused/stopped $WORKER_NAME"
  fi
}

unpause_worker() {
  local st
  st="$(docker ps -a --filter "name=^/${WORKER_NAME}$" --format '{{.Status}}' 2>/dev/null || true)"
  if echo "$st" | grep -qi 'Paused'; then
    docker unpause "$WORKER_NAME" 2>/dev/null || true
    log "unpaused $WORKER_NAME"
  elif echo "$st" | grep -qi 'Exited'; then
    docker start "$WORKER_NAME" 2>/dev/null || true
    log "started $WORKER_NAME"
  fi
}

enable_persistence() {
  if command -v nvidia-smi >/dev/null; then
    nvidia-smi -pm 1 >/dev/null 2>&1 || true
  fi
}

cmd_status() {
  echo "STATE_DIR=$STATE_DIR"
  [[ -f "$FLAG_OK" ]] && echo "ok: $(cat "$FLAG_OK")" || echo "ok: (missing)"
  [[ -f "$FLAG_BLOCK" ]] && echo "BLOCK: $(cat "$FLAG_BLOCK")" || echo "BLOCK: none"
  [[ -f "$FLAG_REBOOT" ]] && echo "NEED_REBOOT: $(cat "$FLAG_REBOOT")" || echo "NEED_REBOOT: none"
  [[ -f "$FAIL_STREAK_FILE" ]] && echo "fail_streak=$(cat "$FAIL_STREAK_FILE")" || true
  echo -n "nvidia-smi: "
  if smi_ok; then echo OK; smi_query; else echo FAIL/TIMEOUT; fi
  echo -n "ollama: "
  if ollama_ok; then echo OK; else echo FAIL; fi
  echo "persistence: $(timeout 5 nvidia-smi -q 2>/dev/null | awk -F': ' '/Persistence Mode/{print $2; exit}' || echo '?')"
  local xid
  xid="$(dmesg_xid)"
  [[ -n "$xid" ]] && echo "dmesg_xid_tail:"$'\n'"$xid" || echo "dmesg_xid: none"
}

cmd_preflight() {
  enable_persistence
  if [[ -f "$FLAG_REBOOT" ]]; then
    log "preflight FAIL: NEED_REBOOT ($(cat "$FLAG_REBOOT"))"
    echo "GPU 曾出现不可恢复故障，请先重启机器后再跑 Vision。" >&2
    return 2
  fi
  if [[ -f "$FLAG_BLOCK" ]]; then
    log "preflight FAIL: BLOCK ($(cat "$FLAG_BLOCK"))"
    echo "Vision 已被看门狗拦住，先: $0 soft-recover 或查 $FLAG_BLOCK" >&2
    return 1
  fi
  if ! smi_ok; then
    mark_reboot "nvidia-smi_timeout_on_preflight"
    log "preflight FAIL: nvidia-smi hang → NEED_REBOOT"
    return 2
  fi
  if recent_xid; then
    mark_reboot "xid_in_journal"
    log "preflight FAIL: recent Xid → NEED_REBOOT"
    return 2
  fi
  if ! ollama_ok; then
    log "preflight: ollama down, restarting…"
    systemctl restart ollama || true
    sleep 3
    if ! ollama_ok; then
      mark_block "ollama_unreachable"
      log "preflight FAIL: ollama still down"
      return 1
    fi
  fi
  # 强制单路并行（保险）
  mark_ok
  log "preflight OK"
  cmd_status
  return 0
}

cmd_soft_recover() {
  log "soft-recover start"
  pause_worker
  # 卸掉可能挂住的 ollama runner
  systemctl stop ollama 2>/dev/null || true
  pkill -9 -f '/usr/local/bin/ollama' 2>/dev/null || true
  pkill -9 -f 'ollama runner' 2>/dev/null || true
  sleep 2
  if ! smi_ok; then
    mark_reboot "nvidia-smi_dead_after_kill"
    log "soft-recover FAIL: nvidia-smi still dead → 需要机器重启（不会自动 reboot）"
    return 2
  fi
  if recent_xid; then
    mark_reboot "xid_seen"
    log "soft-recover FAIL: Xid present → 需要机器重启"
    return 2
  fi
  enable_persistence
  systemctl start ollama
  local i
  for i in $(seq 1 20); do
    if ollama_ok; then
      break
    fi
    sleep 1
  done
  if ! ollama_ok; then
    mark_block "ollama_restart_failed"
    log "soft-recover FAIL: ollama not healthy"
    return 1
  fi
  # 健康后才放行；worker 由调用方或 watch 决定是否 unpause
  mark_ok
  unpause_worker
  log "soft-recover OK"
  return 0
}

cmd_watch_once() {
  enable_persistence
  local bad=0
  local reason=""

  if [[ -f "$FLAG_REBOOT" ]]; then
    log "watch: already NEED_REBOOT, skip soft loop"
    pause_worker
    return 0
  fi

  if ! smi_ok; then
    bad=1
    reason="nvidia-smi_timeout"
  elif recent_xid; then
    bad=1
    reason="xid"
  elif ! ollama_ok; then
    # 忽略刚重启后的短暂窗口，避免误拦
    local active_ns=0
    active_ns="$(systemctl show ollama -p ActiveEnterTimestampMonotonic --value 2>/dev/null || echo 0)"
    local now_ns
    now_ns="$(date +%s%N)"
    # ActiveEnterTimestampMonotonic 单位微秒；粗判 <20s 则跳过
    if [[ "$active_ns" =~ ^[0-9]+$ ]] && [[ "$now_ns" =~ ^[0-9]+$ ]]; then
      local age_ms=$(( (now_ns / 1000 - active_ns) / 1000 ))
      if [[ "$age_ms" -ge 0 && "$age_ms" -lt 20000 ]]; then
        log "watch: ollama starting (${age_ms}ms), skip"
        return 0
      fi
    fi
    # GPU 还能查，但 Ollama 无响应：常见于 runner 卡死
    bad=1
    reason="ollama_down"
  fi

  if [[ "$bad" -eq 0 ]]; then
    mark_ok
    return 0
  fi

  local streak
  streak="$(bump_fail)"
  log "watch FAIL ($reason) streak=$streak"
  mark_block "$reason"

  if [[ "$streak" -ge "$SOFT_AFTER" ]]; then
    if [[ "$reason" == "nvidia-smi_timeout" || "$reason" == "xid" ]]; then
      mark_reboot "$reason"
      pause_worker
      log "watch: escalated to NEED_REBOOT (no auto reboot)"
      return 2
    fi
    cmd_soft_recover || true
  else
    pause_worker
  fi
}

cmd_install() {
  local root
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  local script="$root/scripts/gpu_insurance.sh"
  chmod +x "$script"

  mkdir -p /etc/systemd/system/ollama.service.d
  cat >/etc/systemd/system/ollama.service.d/4090-insurance.conf <<'EOF'
[Service]
# 4090 保险：单请求并行，避免 VLM 叠卡 Xid
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_KEEP_ALIVE=5m"
Environment="OLLAMA_FLASH_ATTENTION=1"
EOF

  cat >/etc/systemd/system/gpu-insurance-watch.service <<EOF
[Unit]
Description=GPU insurance watch-once (4090 / Ollama / BookGraph)
After=network-online.target ollama.service docker.service

[Service]
Type=oneshot
ExecStart=$script watch-once
Nice=10
EOF

  cat >/etc/systemd/system/gpu-insurance-watch.timer <<'EOF'
[Unit]
Description=Run GPU insurance watchdog every 30s

[Timer]
OnBootSec=45s
OnUnitActiveSec=30s
AccuracySec=5s
Unit=gpu-insurance-watch.service

[Install]
WantedBy=timers.target
EOF

  # 开机开 persistence
  cat >/etc/systemd/system/nvidia-persistence-on.service <<'EOF'
[Unit]
Description=Enable NVIDIA persistence mode (4090 insurance)
After=nvidia-persistenced.service
Wants=nvidia-persistenced.service

[Service]
Type=oneshot
ExecStart=/usr/bin/nvidia-smi -pm 1
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

  systemctl daemon-reload
  systemctl enable --now nvidia-persistence-on.service
  systemctl enable --now gpu-insurance-watch.timer
  systemctl restart ollama
  sleep 2
  "$script" preflight || true
  log "install done; timer=$(systemctl is-active gpu-insurance-watch.timer)"
  systemctl status gpu-insurance-watch.timer --no-pager -l | head -15 || true
}

usage() {
  cat <<'EOF'
gpu_insurance.sh {preflight|watch-once|soft-recover|status|install}
EOF
}

main() {
  local cmd="${1:-status}"
  case "$cmd" in
    preflight) cmd_preflight ;;
    watch-once) cmd_watch_once ;;
    soft-recover) cmd_soft_recover ;;
    status) cmd_status ;;
    install) cmd_install ;;
    *) usage; exit 1 ;;
  esac
}

main "$@"
